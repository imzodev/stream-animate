# Saidcue

Turn your keyboard into a live-production command center. Saidcue listens for your custom hotkeys, unleashing audio stingers and on-screen overlays that delight your audience without breaking your flow.

## Highlights
- **Always-on control:** Define global shortcuts (e.g., `<ctrl>+<alt>+c`) that work even when your streaming software is focused.
- **Instant reactions:** Fire sound bites (WAV/MP3) and overlays (PNG/GIF/JPG/Video) with a tap.
- **Speech-to-text typing:** Use OpenAI Whisper to dictate into any focused text field. Toggle with a hotkey or run it always-on, in 99+ languages with auto-detect.
- **AI Assistant:** Press a hotkey, or just say "computer, ask …", speak a question, and an LLM streams a short answer (fact-checker, explainer, tutor, or custom persona) into a floating on-screen panel. Works with any OpenAI-compatible provider.
- **Configurable visuals:** Choose overlay positions, screen duration, and transparency to match your brand.
- **Desktop configurator:** A streamlined UI with file-browser selection, live preview, and hotkey capture makes setup effortless—no manual JSON editing required.
- **Low footprint:** Runs quietly in the background so you can focus on the show.

## Quick Start
1. **Install requirements**
   ```bash
   pip install -r requirements.txt
   ```
2. **Prepare assets**
   - Drop audio clips (WAV/MP3) and overlays (PNG/GIF/JPG/MP4/WEBM/MOV/M4V/AVI/MKV) inside the `assets/` directory.
3. **Configure shortcuts (GUI method - recommended)**
   ```bash
   python main.py --config
   ```
   - Use the desktop configurator to add, edit, and preview shortcuts with a user-friendly interface.
   - Click "Add" to create new shortcuts, use "Browse..." buttons to select files, and "Preview" to test them.
   - Click "Save Changes" when done.
   - To use activator + chorded suffixes, see "Activator + Chorded Suffixes" below.
4. **Alternative: Manual JSON configuration**
   - Copy the template: `cp config/shortcuts.sample.json config/shortcuts.json`.
   - Edit `config/shortcuts.json` to add your hotkeys, sound paths, and overlay settings.
5. **Run automated checks (optional but recommended)**
   ```bash
   python run_checks.py
   ```
   This formats the codebase, runs linting, and executes the test suite.
6. **Launch the companion**
   ```bash
   python main.py --log-level INFO
   ```
   - The application runs in the background with a system tray icon.
   - Right-click the tray icon to access the menu:
     - **Open Configurator** - launch the GUI to edit shortcuts
     - **Quit** - gracefully exit the application
7. **Trigger a shortcut**
   - Press one of the hotkeys you configured and watch the overlay/sound fire instantly.

## Configure Your Hotkeys

### Desktop Configurator (Recommended)
Launch the visual configurator to manage shortcuts without editing files:
```bash
python main.py --config
```

**Features:**
- **Add/Edit/Delete shortcuts** with a user-friendly interface
- **Hotkey capture widget** - click "Capture" and press your desired key combination
- **File browsers** for selecting sounds and overlays
- **Visual position picker** - click "Pick Position..." to select overlay location with your mouse
- **Live preview** - test sounds and overlays before saving
- **Validation** - automatic checks for duplicate hotkeys and missing files
- **Position controls** - set X/Y coordinates and duration with spin boxes or visual picker

### Manual JSON Configuration
Shortcuts are stored in `config/shortcuts.json`. You can also edit this file directly:

```json
{
  "version": "1.1.0",
  "shortcuts": [
    {"hotkey": "<ctrl>+<alt>+1", "sound": "assets/sounds/celebration.wav"},

    {"suffix": "b", "overlay": {"file": "assets/overlays/sample.gif", "x": 960, "y": 540, "duration": 1500}},
    {"suffix": ["g", "h"], "overlay": {"file": "assets/overlays/sample.mp4", "x": 800, "y": 450, "duration": 0}}
  ],
  "activator": {"hotkey": "<ctrl>+<alt>+a", "mode": "press", "timeout_ms": 1500}
}
```

- **`hotkey`**: direct global hotkey (works without activator).
- **`suffix`**: one key or a sequence of keys pressed after the activator within `timeout_ms`.
- **`activator`**: the global key combo that arms the chord mode. Supported modes: `press` (implemented), `hold` (reserved).
- **`sound`**: path to audio file. WAV/MP3 supported.
- **`overlay`**: visual asset path with optional `x`, `y`, `duration` (ms), `width`, `height`.

### Activator + Chorded Suffixes

You can trigger shortcuts by first pressing a global activator and then one or more keys in sequence.

- **Enable**: set `activator.hotkey` and add shortcuts with `suffix` (string or array of strings).
- **Behavior** (press mode):
  - Press and release the activator to arm for `timeout_ms` (default 1500 ms).
  - Press suffix key(s) in order. Matching is prefix-aware; it waits for more keys if your input matches a sequence prefix.
  - Press `Esc` to cancel arming.
- **Notes**:
  - Avoid defining a direct `hotkey` that equals the activator, as it will fire immediately and can be confusing during testing.
  - Numeric suffixes use top-row digits; Numpad digits are not mapped by default.
  - Sequences of 2–3 keys are recommended to fit within the timeout.

## System Tray Control
When running in listener mode, the application displays a system tray icon for easy control.

### Menu (right-click)
- **Open Configurator** — Edit shortcuts without restarting
- **Start/Stop STT** — Toggle the speech-to-text engine. The label also reflects the current state:
  - "Start STT" when idle
  - "Stop STT (currently typing)" when STT is active and typing into the focused window
  - "Stop STT (listening for triggers)" when STT is active and only voice triggers are on
  - "STT (disabled in config)" when STT is configured off (grayed out)
- **Quit** — Gracefully exit the application

### Left-click
A single left-click on the tray icon **toggles STT** (same as the menu's "Start/Stop STT" item). Right-click for the menu.

### Status indicators
The tray icon shows three independent colored dots so you can tell at a glance what the engine is doing:

| Dot | Color | Meaning |
|-----|-------|---------|
| Top-right | 🔴 Red | **STT is active** — the engine is running and listening to the microphone. Independent of typing: you can have STT on with no typing (voice triggers only). |
| Bottom-right | 🔵 Blue | **Typing into the focused window is active** — transcribed text is being typed via pynput. Independent of triggers: you can have typing on with no triggers. |
| Top-left | 🟢 Green / 🟣 Purple / 🩵 Sky | **AI Assistant (fact-checker) phase** — see below. |

The two STT dots can be on simultaneously, so the icon shows four visual states:
- **No STT dots** — STT is off or disabled.
- **Red only** — STT is listening for trigger words (typing disabled).
- **Blue only** — Engine is typing; this rarely happens alone in practice because the engine only transcribes when one of typing/triggers is on.
- **Red + Blue** — STT is on and typing into the focused window (the default "always-on" mode).

Hovering the icon shows a detailed tooltip ("STT: listening", "STT: listening + typing into focused window", etc.). The same information is also available from the menu label.

The base icon is `assets/icon.png` (or a synthesized "SC" badge if no asset is present).

## Speech-to-Text Typing
Saidcue can transcribe your voice in real time and type the result into whichever text field currently has focus. Powered by [faster-whisper](https://github.com/SYSTRAN/faster-whisper) (with an automatic fallback to [OpenAI Whisper](https://github.com/openai/whisper)), it runs entirely on your machine — no cloud calls, no API keys. See [GPU acceleration](#gpu-acceleration-nvidia-optional-but-recommended) to run it on an NVIDIA GPU.

### Quick Start
1. Open the configurator (`python main.py --config`) and switch to the **Speech-to-Text** tab.
2. Tick **Enable speech-to-text (STT)**.
3. Choose an activation mode:
   - **Always on** — the engine starts transcribing as soon as the app launches.
   - **Toggle via hotkey** — capture a global hotkey (e.g. `<ctrl>+<alt>+space`); press once to start dictating, again to stop.
4. By default the engine both **types dictated text into the focused window** and **triggers voice shortcuts** (see [Voice Triggers](#voice-triggers) below). You can untick either sub-option to disable that side-effect.
5. Pick a **Whisper model**. `turbo` is recommended for live dictation; use `base` or `small` on lower-end hardware.
6. Select your **Language** (`auto` lets Whisper detect, or pick a specific code).
7. Pick an **Input device** (or leave it on *System default*).
8. Click **Save STT Settings**. The save returns immediately, but if the model is not yet cached the tool will start downloading it in the background. **Watch the terminal for the progress log** — you'll see lines like:
   ```
   [INFO] saidcue.model_downloader: Whisper model 'large-v3' not cached; downloading from Hugging Face (watch this log for progress) …
   [INFO] saidcue.model_downloader: Whisper model 'large-v3' download complete: /home/irving/.cache/huggingface/hub/models--Systran--faster-whisper-large-v3
   ```
   The model is a CTranslate2 snapshot cached under your Hugging Face cache
   (`~/.cache/huggingface/hub`, or `$HF_HOME`). You can close the configurator
   during the download; it continues in the background.
9. Re-launch the listener (`python main.py --log-level INFO`) and click into any text field. Start speaking — each phrase is typed into the focused window followed by a space.

### Voice Triggers
Each shortcut can declare a **trigger word** or one or more **trigger phrases** that, when spoken, fire the shortcut (plays its sound, displays its overlay, or runs the same code path as the hotkey). The triggers and the focused-window typing are **independent** — you can keep voice triggers active while disabling typing, or vice versa.

#### Configuring a trigger
1. Open the configurator and select a shortcut.
2. In the **Voice Trigger Word (optional)** field, type a single word (e.g. `fail`, `niño`, `OK`).
3. In the **Voice Trigger Phrases (optional, one per line)** field, type one phrase per line. Each phrase is two or more words (e.g. `play fail`, `react with fire`, `que pasa parce`).
4. Both fields can be configured on the same shortcut — the matcher will fire on any single trigger.

#### Matching rules
- **Case-insensitive** — `Fail` and `fail` both match.
- **Word-boundary** — `fail` matches "what a fail" but NOT "failful" or "failsafe".
- **Contiguous for phrases** — `"play fail"` matches "now we play fail here" but NOT "play the fail" (filler words break the match).
- **Same trigger on two shortcuts** — only the first one fires. The configurator warns about duplicates.
- The trigger list in the left panel shows a compact summary (e.g. `🗣️"fail", "play fail"`).

#### Per-shortcut cooldown
To avoid firing the same shortcut many times on overlapping audio chunks of one utterance, each shortcut has a per-shortcut cooldown (default **1500 ms**, configurable via `trigger_cooldown_ms` in the STT block of `config/shortcuts.json`).

#### JSON form
```json
{
  "hotkey": "<ctrl>+<alt>+f",
  "sound": "sounds/celebration.wav",
  "trigger_word": "fail",
  "trigger_phrases": ["play fail", "react with fire"]
}
```

#### Independent control: typing vs triggers
- The hotkey/always-on toggle controls **when the STT engine runs**.
- `type_into_focused_window` (default `true`) decides whether the transcribed text is typed.
- `voice_triggers_enabled` (default `true`) decides whether the engine scans phrases for trigger words.

So with `always_on: false` + a hotkey + `voice_triggers_enabled: true` + `type_into_focused_window: false`, your hotkey turns on listening (which fires voice shortcuts on detected words) but does NOT type into any focused window — useful when you only want reactions on stream.

### Tray / Hotkey Controls
- The tray menu shows **Start STT** / **Stop STT** based on the current state.
- In hotkey mode, the configured hotkey toggles listening on/off at any time.

### Pre-downloading the Whisper model
The first time Whisper transcribes audio for a given model, it has to download a multi-gigabyte checkpoint. To avoid that surprise mid-stream, the configurator checks the cache when you click **Save STT Settings**:

- If the model is already cached, nothing happens — the save just persists.
- If the model is not cached, a background thread starts the download and logs live progress to the terminal at roughly every 10% (`saidcue.model_downloader: Whisper model 'X' download: …%`).

The download continues even if you close the configurator; you can check on it with `python main.py --stt-status` (which now also reports cache state) or trigger it explicitly with `python main.py --preload-stt [--model NAME]`.

### Tips
- **First run downloads the Whisper model** (a few hundred MB for `turbo`); subsequent starts are instant.
- A short **silence threshold** (RMS) prevents typing of pure background noise — increase it if you see unwanted characters.
- **Dedup window** keeps the last N characters you typed so overlapping audio chunks don't double-type.
- The list of supported languages is the union of Whisper's tokenizer + `auto`.

### Requirements
The listener adds these dependencies (all in `requirements.txt`):
- `faster-whisper` (transcription engine — CTranslate2, used by default)
- `openai-whisper` (automatic fallback if faster-whisper can't load)
- `sounddevice` (microphone capture via PortAudio)
- `numpy` (audio buffer math)

Install them with:
```bash
pip install -r requirements.txt
```
On Windows, if `pip` isn't on your PATH, call the venv interpreter directly:
```bash
.venv/Scripts/python.exe -m pip install -r requirements.txt
```

On Debian/Ubuntu you may also need:
```bash
sudo apt-get install ffmpeg libportaudio2
```

`ffmpeg` is required by Whisper for first-use model downloads and any future audio-format conversions.

#### GPU acceleration (NVIDIA, optional but recommended)
faster-whisper runs on CPU (`int8`) out of the box. To use an NVIDIA GPU
(`float16`, several times faster), install the CUDA 12 runtime libraries —
they are **not** bundled with CTranslate2, so they're a separate install:
```bash
.venv/Scripts/python.exe -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
```
The app automatically registers the pip-installed CUDA DLL directories
(`site-packages/nvidia/*/bin`) on Windows at startup, so you don't need to
edit `PATH` yourself — installing the two packages above is enough.

The transcriber auto-detects the GPU at startup. Launch with
`python main.py --log-level INFO` and check the model-load line:
- `backend=faster ... device=cuda` — running on the GPU. 🎉
- `device=cpu` — no usable GPU found; running on CPU (still fine, just slower).
- A `faster-whisper unavailable …; falling back to openai-whisper` warning —
  faster-whisper couldn't initialize at all; the older engine is used instead.

> **Note:** Very new GPUs (e.g. Blackwell / RTX 50-series) may need a newer
> `ctranslate2` build than the one pinned here for CUDA support. If you see
> `device=cpu` despite a working GPU, upgrade `ctranslate2` or use the
> openai-whisper path with a CUDA build of PyTorch instead.

### JSON Configuration
STT settings can also be edited directly in `config/shortcuts.json`:
```json
{
  "version": "1.2.0",
  "shortcuts": [],
  "stt": {
    "enabled": true,
    "always_on": false,
    "hotkey": "<ctrl>+<alt>+space",
    "language": "auto",
    "model": "turbo",
    "device": null,
    "sample_rate": 16000,
    "append_space": true,
    "silence_rms_threshold": 0.005,
    "end_silence_ms": 500,
    "max_utterance_seconds": 12.0,
    "typing_method": "paste",
    "key_delay_ms": 15,
    "indicator_mode": "always",
    "indicator_position": "top-center",
    "dedup_window": 64
  }
}
```
- `enabled` — master switch. When `false`, the engine is not started.
- `always_on` — when `true`, dictation begins on app start. When `false`, the `hotkey` toggles it.
- `hotkey` — pynput-style hotkey, e.g. `<ctrl>+<alt>+space`. Ignored when `always_on` is `true`.
- `language` — a Whisper language code, or `auto`.
- `model` — `tiny`, `base`, `small`, `medium`, `large`, or `turbo` (recommended).
- `device` — `null` for the system default, or the `sounddevice` input device index.
- `append_space` — append a space after each phrase so concatenated phrases don't run together.
- `silence_rms_threshold` — audio quieter than this RMS volume counts as silence.
- `end_silence_ms` — audio is sent to Whisper one whole utterance at a time: it is collected while you talk and transcribed once you pause this long (default 500 ms). Lower = faster triggers, higher = fewer mid-sentence splits.
- `max_utterance_seconds` — continuous speech without a pause is split after this many seconds, at the quietest moment (default 12).
- `typing_method` — how text reaches the focused window. `paste` (default) puts each phrase on the clipboard, presses Ctrl+V once and restores your previous clipboard text. `keys` sends one synthetic keystroke per character; use it only for apps that block paste. Fast keystrokes get dropped by some apps — Windows 11 Notepad turned "Una cocina pequeña" into "Una ina pequeéa".
- `key_delay_ms` — pause between keystrokes when `typing_method` is `keys` (default 15).
- `indicator_mode` — when the floating "Listening" capsule is shown: `always` (default — up whenever the microphone is on, so you can see at a glance that Saidcue is running and listening), `dictating` (up only while it types what you say) or `never` (hidden; nothing pops up on stream, not even command feedback). It never takes focus or blocks clicks. The old `show_indicator` boolean is still accepted: `false` means `never`.
  The capsule has two looks: a **small red mic** when the microphone is open but nothing is being typed (waiting for a voice command), and the **full yellow capsule** — mic, "Listening" label and a live waveform — while it is actually transcribing what you say. Command feedback (✓ / ✗) always uses the full capsule.
- `indicator_position` — `top-center` (default), `top-left`, `top-right`, `bottom-center`, `bottom-left` or `bottom-right` on the primary screen.
- `chunk_seconds` — legacy, ignored. Fixed-length slicing cut words in half and made Whisper invent text (e.g. "¡Gracias!") on the fragments.
- `dedup_window` — number of recent characters used for tail-based dedup.

## Voice Commands
Control the PC by voice. Start a phrase with the **wake word**, then say a command. Normal talking on stream never triggers anything, because the phrase has to *start* with the wake word.

- "**computer, terminal two**" / "**computer, terminal server**" → switches to that Windows Terminal tab (by number or name) and brings it to front
- "**computer, tab gmail**" / "**computer, the gmail tab**" / "**computer, tab with gmail**" → switches to that tab. The name can come first or last, and the search covers the browsers *and* Windows Terminal
- "**computer, go to spotify**" → brings the window whose title contains *spotify* to front
- "**computer, dictate in notepad**" → focuses that window and turns dictation typing on
- "**computer, start dictation hello how are you**" → turns dictation on *and* types "hello how are you": keep talking after the command, no pause needed. "**dictation on**" / "**dictation off**" work too
- "**computer, type see you at five**" / "**escribe nos vemos a las cinco**" → types just that sentence (accents and punctuation as heard) without turning dictation on
- "**computer, next song**" / "**pause**" → media keys
- "**computer, turn the volume down**" / "**volume up**" / "**turn it up**" → ±10% ("**volume down a lot**" → ±30%)
- "**computer, set the volume to 50**" / "**volume to fifty percent**" / "**set volume to half**" → exact level
- "**computer, mute**" / "**turn off the sound**" / "**volume off**" → muted; "**unmute**" / "**turn the sound on**" / "**volume on**" → unmuted. These are exact, not toggles: saying "mute" twice stays muted.
- "**computer, save**" / "**copy**" / "**paste**" / "**undo**" / "**new tab**" / "**close tab**" → keyboard shortcuts
- "**computer, open youtube**" / "**open twitch**" / "**open notepad**" / "**open calculator**"
- "**computer, click subscribe**" / "**click search**" → presses the button or link with that label in the front window, or puts the cursor in the text box (then say "computer, start dictation" to type into it)
- "**computer, skip ad**" → clicks YouTube's *Skip* button (also when YouTube shows it in Spanish, Portuguese, French or German); says "No ad to skip" otherwise
- "**computer, press enter**" / "**hit enter**" / "**submit**" / "**send it**" → presses Enter, to submit the form or message you just typed. Spanish "presiona enter" / "enviar" work too
- "**computer, ask how tall is Everest**" / "**explain …**" / "**what is …**" / "**who is …**" / "**why …**" / "**how …**" → asks the AI Assistant and shows the answer in its panel. "**computer, ask a question**" (or just "**computer, assistant**") starts listening, then you say the question. Needs the AI Assistant set up (see below)
- "**computer, scroll down**" / "**scroll up**" → scrolls one screen, so you see the next part of the page. "**scroll down a little**" nudges it, "**scroll down more**" goes three screens, and "**scroll to top**" / "**scroll to bottom**" go all the way

### When a Command Isn't Understood
- **Settings → Voice Commands → 🕘 Recent commands** lists what was heard after the wake word, what ran, and the result. Only commands are kept (never dictation), in `command_history.jsonl` in the Saidcue settings folder.
- With dictation off, Whisper is primed with the command words, so "next tab" isn't written "next tap". This matters most when the speech language is set to something other than English.
- A phrase that doesn't match is listened to a second time, in English, with the same hint. A misspelled wake word ("Compiuter") gets that second listen too.
- Near misses are accepted when they are clearly one command: "scroll dawn", "snap lift", "escroll down", "lunch spotify". A near miss must have the same number of words, so "send the message" never becomes "send message".
- Speech is told from silence by Silero VAD (bundled with faster-whisper), so fans and keyboards don't run phrases together and soft speech isn't cut off.

#### Measuring accuracy
`tools/accuracy/` scores how many spoken commands are understood, through the same path the app uses (speech detection, Whisper, matching), without clicking anything:

```bash
python tools/accuracy/record.py build/accuracy/mine      # record your own voice (once)
python tools/accuracy/evaluate.py build/accuracy/mine    # score it with your settings
python tools/accuracy/evaluate.py build/accuracy/mine --compare   # what each improvement is worth
python tools/accuracy/synth.py --out build/accuracy/synth --noise 18   # robot-voice set, no mic needed
```

`python main.py --transcribe clip.wav` runs one 16 kHz WAV through the configured model and prints what was heard and which command it would run (handy to check that a build can hear).

### Controlling the Whole Computer
- **Apps:** "**computer, open OBS**" / "**launch spotify**" / "**start discord**" opens any app from the Start menu (desktop and Store apps). When several match ("open visual studio") you pick from a list. "**open github dot com**" opens the site. "**close spotify**" closes that app's window.
- **Windows:** "**switch window**" (numbered list of open windows), "**minimize**", "**maximize**", "**restore window**", "**close window**", "**snap left**" / "**snap right**", "**next monitor**", "**previous window**" (Alt+Tab), "**show desktop**", "**task view**", "**start menu**", "**notifications**", "**full screen**". "**go to spotify**" also finds a window by its program name when the title is a song.
- **Any key:** "**press escape**", "**press control shift t**", "**press tab 3 times**", or just "**computer, escape**" / "**backspace five times**" / "**alt f4**". "press …" with something that isn't a key clicks the button with that label.
- **Text cursor:** "**end of line**" / "**start of line**", "**top of document**" / "**end of document**", "**next word**" / "**3 words left**", "**select word**", "**select line**", "**select 3 words**", "**delete word**" / "**delete 2 words**", "**delete line**", "**select all**", "**new line**", "**cut**", "**find**".
- **Mouse at the cursor:** "**click**", "**right click**", "**double click**", "**middle click**", "**mouse up**" / "**mouse left 5**" (40 px steps), "**mark**" then "**drag here**". "**right click report.pdf**" / "**double click …**" work on a label.

### Number Labels: Click Anything
"**computer, show numbers**" puts a small number on every button, link, menu item, icon and text box in the window in front (and in an open right-click menu), even the ones without a name. Then just say the number:

- "**12**" clicks it (or puts the cursor in it, for a text box). "**right click 12**", "**double click 12**" also work.
- The numbers stay up and redraw after each click, so you can keep going: "show numbers", "4", "9", "2". They close when you say "**hide numbers**" or "**cancel**", when you focus a text box (so you can dictate), after 30 seconds of silence, or when you say any other wake-word command.
- "**click reply**" when there's a *Reply* button under every comment doesn't guess: it numbers just those buttons and waits.

### Mouse Grid: Point Anywhere
For things UI Automation can't see (games, drawing apps, remote desktops, video players), "**computer, mouse grid**" lays a numbered 3×3 grid over the screen ("**window grid**" for just the window in front). Each number zooms into that cell and the mouse follows. A few numbers reach any pixel. Then:

- "**click**", "**right click**", "**double click**", or "**move**" (leave the mouse there). "**click 7**" zooms and clicks in one go, and "**53**" zooms twice.
- "**mark**", then pick the drop point on the new grid and say "**drag here**", to drag.
- "**back**" undoes a zoom, and "**cancel**" closes the grid.

While a list, the number labels or the grid is on screen, its answers ("two", "12", "click", "cancel") work **without the wake word** (`overlay_without_wake_word`, on by default). Anything else you say is typed as usual.

**Limitation:** Windows does not let a normal app control windows that run as administrator (Task Manager, installers, some games' launchers). Voice commands can't click or type into those. Run Saidcue as administrator if you need to.

### Picking Between Tabs
When a tab command matches **more than one tab**, Saidcue does not guess. A small
numbered list appears on screen with the matching tabs and waits for you:

1. You have three YouTube tabs open and say "**computer, tab youtube**" (or
   "**computer, the youtube tab**" — the name can come first or last).
2. The list shows "1. YouTube", "2. Never Gonna Give You Up — YouTube", …
3. Say "**two**" (or "**computer, two**") to switch to the second one, or click it with the mouse.

It works the same for every window of every app that has tabs (the browsers and
Windows Terminal), and the list never takes the keyboard focus away from the window
you were in. It closes itself after ~20 seconds, when you say "cancel", or when you
say another wake-word command.

If Whisper splits your phrase in two ("computer" … "youtube tab"), the bare wake
word waits a few seconds for the rest of the command, so you don't have to say it
in one breath.

When several tabs share a name — four "Windows PowerShell" tabs — the list shows
their position ("tab 2/4"), because the name alone cannot tell them apart.

Clicking and scrolling use Windows UI Automation, which sees web pages' buttons, links and text boxes by their labels, without moving the mouse. Exact labels win over partial ones ("click skip" picks *Skip*, not *Skip navigation*), and the browser's own Close/Minimize buttons and per-tab buttons are never clicked by voice. Buttons without a label can't be clicked by name; use "show numbers" for those. If a window doesn't support UI Automation scrolling (e.g. Firefox), the mouse wheel is used over the window's centre and the cursor is put back.

The commands are a built-in English set; the settings window's **Voice Commands** tab lists every one with a checkbox to turn it off. The on-screen pill confirms each command (✓ / ✗, or "Thinking…" while the AI works). A command is never typed into the focused window.

**Wake word:** pick one of the presets (`computer`, `hey computer`, `assistant`, `hey assistant`, `companion`) or type your own. Two-word wake words like "hey computer" misfire less, because ordinary sentences rarely start with them.

**Dictation editing** works while typing mode is on, with no wake word, but only when the *whole* phrase is the command: "new line", "new paragraph", "scratch that" (erases the last phrase), "delete word", "select all", "stop typing". To submit what you typed, say "**press enter**", "**submit**" or "**send it**" (also "hit enter", "press return", "send message", "enter") after a short pause; it presses Enter, which sends a chat message or submits a form. "New line" only adds a line, in the same way.

**Symbols** while dictating (or in "computer, type …"): say "**símbolo**" (or "signo", "symbol") followed by the name, anywhere in a sentence. "cien símbolo por ciento" → `cien%`, "ruta símbolo diagonal usuarios" → `ruta/usuarios`, "signo de pesos 50" → `$50`, "juan símbolo arroba gmail" → `juan@gmail`. Spanish and English names: diagonal/slash `/`, barra invertida/backslash `\`, guion/hyphen `-`, guion bajo/underscore `_`, por ciento/percent `%`, pesos/dollar `$`, numeral/hash `#`, arroba/at `@`, punto/dot `.`, coma `,`, dos puntos `:`, punto y coma `;`, más/plus `+`, igual/equals `=`, asterisco `*`, abre/cierra paréntesis `( )`, corchete `[ ]`, llave `{ }`, comillas `"`, abre/cierra interrogación `¿ ?`, menor/mayor que `< >`, euro `€`. Symbols like `/` and `@` join the words on both sides, `%` and `,` join the word before, `$` and `(` the word after. Without the prefix the words are typed as words ("dos más dos"). "Dollar sign" and "percent sign" need no prefix.

**AI fallback** (`ai_fallback: true`): a wake-word phrase that matches no command goes to the AI Assistant's LLM ("computer, open paint and search for taco recipes", "computer, in notepad turn on word wrap"). The AI can only use the same actions as the built-in commands: there is no way to run shell commands. You can say a command twice in one breath ("computer skip ad, computer skip ad") and it still matches.

- **Several steps:** the AI looks at the window, acts, then looks again, until it's done (at most `max_agent_steps` rounds, default 6). The pill shows each step. It runs in the background, so you can say "**stop**" (no wake word needed) at any time, start another command, or press the stop hotkey (`agent_stop_hotkey`, default Ctrl+Alt+Backspace).
- **Clicking** (`ai_clicks`, on by default): the AI is sent the *names* of the buttons, links and text boxes in the window in front and can click them. Before a click on anything that sounds destructive (delete, buy, send, post, close, …) it asks "Click “Delete”? Say yes or no". Nothing is clicked unless you say yes within 20 seconds.
- **Vision** (`ai_vision`, **off** by default): the AI can take a screenshot of the window in front when the names aren't enough (icons, games, canvases) and click a spot on it. Screenshots are sent to your LLM provider, and the model must accept images.
- **Always blocked:** pressing Enter, typing into a terminal, blind mouse clicks, and more than 8 actions per step.

To pick the right window or tab, the AI is sent your open window titles and tab names. With clicking on, it also gets the window's button labels, and with vision on, screenshots. Turn these off if they may show anything you don't want sent to your LLM provider.

```json
"voice_commands": {
  "enabled": true,
  "wake_word": "computer",
  "dictation_editing": true,
  "ai_fallback": false,
  "overlay_without_wake_word": true,
  "ai_clicks": true,
  "ai_vision": false,
  "max_agent_steps": 6,
  "agent_stop_hotkey": "ctrl+alt+backspace",
  "disabled_commands": ["open_twitch"]
}
```
- `disabled_commands` takes command ids (`save`, `next_track`, `browser_tab`, …); the settings tab writes it for you.
- Commands are spoken in English. If Speech-to-Text `language` is set to another language, Whisper may spell English command words differently; `auto` or `en` works best.
- Tip: Windows Terminal tabs are all called "Windows PowerShell" by default. Rename them (right-click a tab → Rename) so you can say their names, or use numbers ("computer, terminal two"). If several of them match, the picker lists them with their position ("tab 2/4") so you can still tell them apart.

## AI Assistant (Fact-Checker)
Press a global hotkey, speak a question, and an LLM streams a short answer into a small always-on-top panel. The fact-checker runs on a **separate microphone handle and separate Whisper instance** from the STT engine, so voice triggers and dictation keep working while the answer renders.

### Setup
1. Set an environment variable with your API key. The name is configurable; the default is `LLM_API_KEY`.
   ```bash
   export LLM_API_KEY=sk-...
   ```
2. Open the **Configurator → AI Assistant** tab. The status line shows "✓ loaded from environment variable 'LLM_API_KEY'" when the key is present, or a red "✗ not set" otherwise. The key is never displayed, only its presence.
3. Pick a **base URL** and **model**. Anything that speaks the OpenAI Chat Completions streaming protocol works:
   - `https://api.openai.com/v1` — `gpt-4o-mini`, `gpt-4o`, …
   - `https://api.deepseek.com/v1` — `deepseek-chat`
   - `https://api.minimax.com/v1` — your MiniMax model name
   - `http://localhost:11434/v1` — local Ollama
4. Pick a **persona**. Built-in presets:
   - **Fact-checker** — verifies a claim with verdict + reasoning + one source.
   - **Explain like I'm 5** — three sentences, one analogy.
   - **Socratic tutor** — responds with a single probing question.
   - **Devil's advocate** — steel-mans the strongest counter-argument.
   - **Custom** — supply your own system prompt.
5. Set a **toggle hotkey** (e.g. `<ctrl>+<alt>+q`).
6. Save the configuration. The fact-checker is now active.

### Ask by voice
With voice commands on, you do not need the hotkey. Start with your wake word:
- **One sentence:** "computer, ask how tall is Everest", "computer, explain quantum computing", "computer, what is a heron", "computer, who is Ada Lovelace", "computer, why is the sky blue", "computer, how many moons does Mars have". The question is sent straight away and the answer streams into the panel. Spanish works too: "computer, pregunta …".
- **Two steps:** say "computer, ask a question" (also "computer, assistant" or "computer, I have a question"), then say the question after the panel opens. It is sent after a short silence, exactly as with the hotkey.
- Saying a question while the assistant is already listening replaces what it heard and sends it. While it is answering, a new question is refused until it finishes; press the cancel hotkey to stop an answer.
- These commands appear under **AI assistant** in the Voice Commands tab and can be switched off one by one. Like the hotkey, they need the AI Assistant configured and the speech engine running.

### How it works
- **Press the hotkey** → a daemon thread opens a microphone stream and starts transcribing audio with Whisper.
- **Speak your question.** Transcribed chunks are concatenated; the question "ends" after 1.5 seconds of silence (or 30 seconds, whichever comes first).
- **The question is sent to the LLM.** Tokens stream back over Server-Sent Events.
- **The answer panel** appears in the bottom-right of the screen, typewriter-style, with the persona label and current phase ("listening" / "thinking" / "streaming" / "done" / "error"). Click and drag the title bar to move it; click × to hide.
- **Press the hotkey again** mid-stream to cancel. The connection is closed and the panel hides.

### Tray indicator
The top-left dot shows the fact-checker phase:
- 🟢 **Green** — listening (microphone open, capturing your question)
- 🟣 **Purple** — thinking (transcribed, waiting on the LLM)
- 🩵 **Sky blue** — streaming (tokens flowing into the panel)
- (no dot) — idle (the feature is wired but you haven't started a question) or unconfigured

The "Toggle Fact-Checker" entry in the right-click tray menu has the same effect as the hotkey.

### Troubleshooting
- **"API key not set":** set the environment variable in the same shell that launches the app. Restart the app after changing it.
- **"Auth failed":** the API key is wrong or the base URL is for a different provider. Double-check both.
- **"Could not reach LLM":** check the base URL and your network connection. For local Ollama, make sure the server is running.
- **Empty answer:** the LLM service is reachable but returned no tokens. Check the model's `max_tokens` setting — a low value can cause empty responses.
- **API key safety:** the key is read from the environment at request time and never written to `config/shortcuts.json`. The configurator shows only "loaded" or "not set" status, never the key itself. Error bodies in logs are redacted.

### Config block reference
```json
"llm": {
  "base_url": "https://api.openai.com/v1",
  "model": "gpt-4o-mini",
  "api_key_env": "LLM_API_KEY",
  "persona": "fact_checker",
  "system_prompt": null,
  "temperature": 0.3,
  "max_tokens": 512,
  "toggle_hotkey": "<ctrl>+<alt>+q",
  "timeout_seconds": 30,
  "thinking": "separate",
  "reasoning_effort": "default"
}
```

- `thinking` — how reasoning that arrives inline in the answer (`<thinking>…</thinking>`) is shown: `separate`, `strip` or `keep`. It only changes the display; the model still reasons and you still wait for it.
- `reasoning_effort` — how much the *model* reasons before answering: `default` (send nothing), `none`, `minimal`, `low`, `medium` or `high`. Anything but `default` is sent as the OpenAI-style `reasoning_effort` field. It is the way to make a reasoning model (o-series, GPT-5, Gemini, MiniMax and similar) answer faster, and it also applies to the AI voice fallback. Which values a model accepts differs: if requests fail with HTTP 400, go back to `default`. Non-reasoning models such as `gpt-4o-mini` have nothing to turn off. In the settings window it is the **Model reasoning** drop-down.
- If a reasoning model spends its whole token budget thinking and returns no answer, Saidcue reports "ran out of tokens while reasoning". Lower the reasoning effort or use a non-reasoning model.

## Logging & Troubleshooting
- **Structured logs:** All components share the standard Python logger. Use `--log-level DEBUG` for verbose output. Events include application start/stop, hotkey registration, trigger execution, and overlay/sound warnings.
- **Missing assets:** The app logs a warning if referenced files are absent. The configurator also validates files when saving and shows warnings for missing assets.
- **Configurator preview issues:** If sound or overlay previews fail, check that:
  - File paths are correct and files exist
  - Audio files are in supported formats (WAV/MP3)
  - Overlay files are in supported formats (PNG/GIF/JPG/MP4/WEBM/MOV/M4V/AVI/MKV)
- **System tray not showing:** If the tray icon doesn't appear, your desktop environment may not support system trays. You can still quit the application with `Ctrl+C` in the terminal.
- **Qt platform plugin:** If you see `Could not load the Qt platform plugin "xcb"`, install the missing dependencies (Ubuntu: `sudo apt-get install libxcb-cursor0`).
- **Global hotkeys on macOS:** Approve the accessibility prompt so the listener can capture shortcuts while other apps are focused.
- **Activator disarms immediately**: Ensure you’re on the latest code (we ignore the activator’s last press as a suffix), your suffix is defined (string or array), and there’s no direct hotkey equal to the activator.
- **STT shows as disabled in tray:** The tray menu reflects the engine state in real time. If the **Start/Stop STT** entry is greyed out, run with `--log-level INFO` and look for messages from `saidcue.stt` and `saidcue.application`. Common causes:
  - The hotkey couldn't be registered (bad format). The engine accepts both `<ctrl>+<alt>+9` and bare `ctrl+alt+9` and is logged as the canonical form.
  - The microphone device couldn't be opened (e.g. wrong device index, missing PortAudio, permission denied). Look for `Cannot start STT microphone:` in the log.
  - The Whisper model failed to load (network blocked on first use, or insufficient disk/memory).
- **Debugging STT interactively:**
  - `python main.py --stt-status` prints the parsed STT configuration and exits without starting the listener. Use this to confirm the config file is being read correctly. The output also shows whether the configured Whisper model is already cached locally.
  - `python main.py --preload-stt` downloads the Whisper model declared in the config and exits. Combine with `--model NAME` (e.g. `tiny`, `base`, `small`, `medium`, `large`, `turbo`) to download a specific model. Useful for scripted installs: `python main.py --preload-stt --model turbo` will fetch the model with live progress in the terminal and exit before the GUI ever starts.
  - `python main.py --log-level DEBUG` shows every state transition (engine start/stop, hotkey toggle, mic open/close, transcription calls, typed character counts).
  - The `STTEngine.status()` method returns a JSON-serializable dict with `running`, `active`, `mic_open`, `transcriber_loaded`, `model`, `language`, `device`, `chunk_seconds`, `always_on`, `hotkey`, `typed_chars`, `started_at`, and `last_error` — useful for custom diagnostics.

## Building the Installers
The version lives in two places that must agree with the landing page:
`installer/windows/saidcue.iss` (`MyAppVersion`) and `installer/linux/build.sh`
(`VERSION`). The `.deb` file name carries the version, so the download links on
the landing page have to be updated too.

**Windows** (needs PyInstaller and Inno Setup 6):
```bash
pyinstaller installer/windows/saidcue.spec --noconfirm --distpath dist --workpath build/win
& "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" installer/windows/saidcue.iss
```
Output: `installer/windows/output/SaidcueSetup.exe`.

**Linux** (everything happens inside Docker — this machine is Windows):
```bash
docker build -f installer/linux/Dockerfile -t saidcue-linux-build .
docker run --rm -v "$PWD/installer/linux/output:/output" saidcue-linux-build
```
Output: `installer/linux/output/Saidcue-x86_64.AppImage` and
`saidcue_<version>_amd64.deb`.

Two things the Linux build has to do by hand, because PyInstaller gets them
wrong on Linux:
- The Qt platform plugins are collected explicitly in `installer/linux/saidcue.spec`.
  PyInstaller's Qt hooks look for them in the Windows wheel layout, so without
  that the frozen app has no `xcb` plugin and cannot open a window.
- `libglib` is copied into the bundle by `build.sh` *after* the PyInstaller run.
  Installing it before the build makes PyInstaller 6.22 collect the plugins twice
  and fail with a file/directory conflict.

`pynput` also needs its X11 backend, which it picks at runtime, so
`pynput.keyboard._xorg`, `pynput.mouse._xorg` and `Xlib` are listed as hidden
imports.

## Power Tips
- **Layer multiple shortcuts:** Build themed reactions (victory, defeat, raid) with unique audio/visual combos.
- **Stay organized:** Keep assets in `assets/sounds/` and `assets/overlays/` to simplify sharing setups.
- **OBS pairing:** Pin the overlay window to your stream layout or capture the transparent window directly for picture-perfect reactions.

## Contributing & Support
- Open issues or suggestions in this repo to share new ideas or report glitches.
- Refer to `spec_document.md` for deeper design context and upcoming milestones.
- Pull requests that enhance usability, add new overlay effects, or expand shortcut options are welcome.

## License
This project is licensed under the [MIT License](./LICENSE), giving you freedom to use, modify, and redistribute the tool in open-source or commercial streams.
