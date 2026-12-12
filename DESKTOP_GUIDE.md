# Watch a drive without making another video

Unzip the **Windows x64** archive to your computer and double-click **TeslaCam.exe**. Keep the whole extracted folder together. On **Apple Silicon macOS 14 or newer**, unzip the native archive and move **TeslaCam.app** to Applications. Use a build you trust: personal builds are not signed with a Windows publisher certificate or notarized by Apple. Do not disable your system's security settings. Neither platform needs a terminal, Python, FFmpeg installation or Google account to watch.

## Watch

The portable window title includes its build revision. After replacing a build, extract the **whole** new archive and launch that copy; the revision distinguishes it from an older extraction.

Choose **Open recording folder** and select a TeslaCam drive, a Saved/Sentry/Recent folder, or an event. Select an event time or **Full day** under a recording source. Flat RecentClips timestamps are individually selectable. Library discovery reads names, event metadata and clip headers; selecting a recording indexes its sample timestamps. Days follow the filename's local calendar time and split recordings at midnight. Events keep their full duration across midnight. On large drives indexing can take a moment.

Front is centered above rear; left/right repeaters and pillars sit on their respective sides. The display scales to your screen, not the other way around. **Space** plays/pauses, **Left/Right** move five seconds, **F/Escape** enter/leave full screen, and **M** mutes. Front audio starts on if a compatible output device and source track are available. Seeking or buffering clears all camera views together. Watch creates no intermediate media and requires no destination.

**Not recorded** means no sample covers this instant. **Unreadable** means a file exists but could not be read or decoded. Timeline marks show where all-camera gaps were skipped; hover over the timeline for times and lengths. An unreadable group of unknown duration gets a diagnostic marker, not a guessed minute. Overlapping copies of a camera are flagged; select the individual event to disambiguate them.

## Export

Pause at a representative point, select **Export recording**, and review the actual export preview, audio setting and location setting before choosing a destination outside the recording source. Camera tiles are padded, never scaled to fit. A larger source can enlarge the entire output. No camera labels or borders cover recorded pixels in the desktop exports.

| Choose | Result |
|---|---|
| **High-quality MP4** | H.264 CRF 16, native tile dimensions, original sample transitions, optional front AAC audio. This is compressed, **not pixel-lossless**. |
| **MP4 for YouTube** | Makes just one MP4 from the selection. **Muted** and **no app-added location** by default. Review before rendering. It does not sign in or upload. |
| **Lossless FFV1 master** | An archive ending in **`.master.mp4`**. It uses FFV1, not H.264, and preserves decoded camera pixels, exact frame timing and unresampled front PCM. No decorations. Use a player with FFV1-in-MP4 support. This can be much larger than the inputs. |

Exports currently support even-sized, square-pixel, progressive, unrotated 8-bit SDR YUV 4:2:0 cameras with matching color descriptions. The master uses a video clock derived from the source samples: **24 fps, 36 fps and mixed rates are not rounded to milliseconds**. The app decodes the finished file to verify every composite sample's start, end and pixels, and checks original PCM values and sample timing before publishing it. Missing-camera tiles are black and all-camera gaps are skipped as in Watch. Silence fills missing front audio. The final video sample ends at its exact boundary; a genuine audio sample spanning that boundary keeps its own exact end. Unreadable/overlapping video, incompatible color/audio, or a cut that would shift front audio by a fractional sample is refused, not silently resampled. A master is not a copy of every original container, metadata field or encoded bitstream.

Review free-space estimates (actual sizes vary). Rendering and decode validation run in the background. **Cancel export** removes the incomplete temporary output. New files are published only after validation; an existing filename is never overwritten. The master's `teslacam_timeline` metadata maps its timeline back to the recording clock, including skipped gaps. Both the filename and the export receipt distinguish it from an upload; **masters are never offered for YouTube or cleanup**. Existing Matroska masters are left alone. Day location panels, when enabled, follow the current event instead of assigning the first event's address to the whole day. Hiding app-added metadata **cannot redact** signs, plates or details already visible in a camera image.

## Upload, verify, then optionally reclaim space

Only choose **YouTube uploads** if you want to send a prepared copy. With no copies yet, it takes you back to the library or opens **MP4 for YouTube** for your selected recording. Once prepared, choose the title and visibility. Account setup and file details are expandable; progress, playback review and cleanup appear only at their respective stages. Opening any of these local views does not contact Google.

1. In your own Google Cloud project, enable **YouTube Data API v3**. Configure the OAuth consent screen and add yourself as a test user if the app is in testing. Create an OAuth client of type **Desktop app** and download its JSON. Use the private setup control in the uploads window, not the recording drive, repository or a chat, to supply it. Protect the downloaded JSON yourself.
2. Sign in through the **system browser** with the channel owner. The upload scope sends the video; the read-only scope checks processing as its owner. The app uses Windows Credential Manager or macOS Keychain for credentials, not the footage folder or the receipts database. Google testing-mode refresh tokens can expire; reconnect if prompted. Google quota, unverified-project restrictions and channel eligibility still apply.
3. Select the app-prepared upload MP4, review the visibility (**Private** by default) and explicitly start transfer. On interruption, reopen this same receipt and resume/status-check instead of starting another upload. If completion cannot be identified safely, check your channel in YouTube Studio before taking further action.
4. **Transferred** means YouTube returned a video ID, not that processing or high-resolution playback is complete. Refresh the processing status, then open the watch link as the owner. Check that the **desired resolution is actually selectable**, play several parts, and explicitly confirm playback quality in the app.
5. Only then can you separately confirm Trash/Recycle Bin for **that exact app-created upload copy**. Originals, local MP4s and FFV1 masters are never eligible. Changed, moved, linked or unidentifiable files are refused; there is no permanent-delete fallback. Receipts stay on this computer. Trashing may not free space until **you** empty the OS Trash. **YouTube transcodes uploads; it is not an original-quality backup.**

## For builders only

Use native Python **3.12** in an isolated environment, install `requirements-build.txt`, then run `python packaging/build_desktop.py`. Windows builders need standalone x64 FFmpeg/FFprobe together (use `--ffmpeg-dir` for the real binaries, not shims). macOS builders need Apple Silicon, Xcode command-line tools and `make`. The default macOS helper build compiles a pinned FFmpeg source archive; no Homebrew libraries are needed on the user's Mac. Both packages contain Python, Qt, decoder libraries, both command-line media tools and license notices.

For development, `python teslacam_desktop.py` launches the same UI. `python -m unittest discover -v` uses synthetic recordings; building the test inputs needs an FFmpeg with lavfi and libx264. Set `QT_QPA_PLATFORM=offscreen` for headless tests and `TESLACAM_NATIVE_TEST=1` for the actual 2896×1876 + five 1448×938 mixed-rate workload. Tests use no personal recording, live Google account or publication.

The manually dispatched **Personal desktop builds** workflow targets Windows x64 and a native Apple Silicon runner, producing separate portable archives. It unpacks and smoke-tests each on a fresh VM without installing the project or media tools. Defining the workflow is not evidence that a particular Mac artifact has built or launched; check its actual run. The old CLI and its installation scripts remain separate: see [the CLI guide](USER_GUIDE.md).
