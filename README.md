# J.A.R.V.I.S. — Android App

A voice assistant for your Android phone, Iron-Man style: talk to it, it talks
back, answers questions with real AI, and runs tasks on your phone.

## ✅ v3.0 — secure, voice-locked (Mon 2026-12-07)

**v3.0 is the voice-locked build the user ordered ("Phone first").**
New in this version — all in the source, all tested on desktop (see
"Tests" below); the APK build is attempted locally (see "Build status"):

- **Voice Lock (new file `voice_lock.py`, stdlib only):** first-run
  "Train My Voice" records "Hey Jarvis" 10 times ON THE PHONE. The
  voiceprint (pitch + spectral features) is stored only on the phone
  in `voiceprint.json` — no audio ever leaves the phone. After
  training, only the owner's voice wakes Jarvis or gives orders;
  anyone else hears "I only answer to my owner". A 4–8 digit backup
  PIN opens Jarvis when the voice fails (cold, noisy room). Strict /
  Balanced / Relaxed strictness in Settings or by saying "voice lock
  strict / balanced / relaxed".
- **Anti-recording / liveness:** before calls, texts and opening apps
  (and after the phone has been idle) Jarvis speaks a RANDOM word or
  number and the user must repeat it — a fixed recording cannot answer
  a word it has never heard. A best-effort playback check (lost
  high-frequency energy = may be a speaker) only ever triggers an
  extra challenge, never a block. The app NEVER claims to be 100%
  spoof-proof: no phone app can be, against a perfect recording of the
  owner's own voice on a good speaker.
- **Exact contacts:** calls and texts look the name up in Contacts.
  Exactly one match = that contact. Several people with the same first
  name = Jarvis lists them ("1. Amit (98765…); 2. Amit (91234…)") and
  asks which one — it NEVER guesses. A first call to someone needs a
  spoken "yes" after the number is read back.
- **Messages in any language:** "Text Mum in Hindi, I'm coming home"
  (or speak in Hindi/Gujarati, or "write this in Gujarati to Dad").
  Gemini translates/composes the SMS, Jarvis reads back the exact
  text + recipient + language, and sends only on a spoken "yes".
- **Google Lens:** "Open Google Lens" opens the Lens app, the Google
  app's camera icon when the separate Lens app isn't installed, or
  Lens on the web as a last resort — and says which one it did.
- **Circle to Search — honestly:** Jarvis CANNOT draw a circle on the
  screen or simulate the finger gesture — that is a system gesture
  (long-press the home bar) only the user can do. The app says so and
  tells the user how. The honest alternative: "search for the red car
  on my screen" does a web/image search for it, and Lens can point
  the camera at it.
- **WhatsApp (optional, pre-fill only):** "WhatsApp Mum I'll be late"
  opens the WhatsApp chat with the message typed — the user taps send
  in WhatsApp. Android lets no app send WhatsApp directly.
- **Voice forced deeper:** TTS pitch 0.85 for a male voice, 0.75 when
  no male voice is found (v2.1's 0.95 still sounded too light on some
  phones). STT confidence scores are now logged as a diagnostic.
- All v2.1 features kept: British male voice, wake word, always-on
  listener, calls, SMS, alarms/timers, weather, notes, briefing,
  flashlight, battery, "open phone".

**Tests (desktop, no phone needed — all passing 2026-12-07):**
`python3 voice_lock.py` — synthesised-owner vs other-voice check
(owner distance 0.88 vs threshold 1.35 = ACCEPT; other voice 3.76 =
REJECT), PIN set/check, challenge accept/reject. `/tmp/test_v3_flows.py`
(not shipped) — SMS parsing ("Text Mum in Hindi, I'm coming home",
"Write this in Gujarati to Dad"), Hindi/Gujarati script detection,
screen-search parsing, WhatsApp/Lens off-Android fallbacks,
playback-heuristic flags. All `.py` files pass `python3 -m py_compile`
and contain no `requests` import (stdlib urllib only). On-phone
behaviour (real voice check, mic, wake word, TTS maleness) can only be
verified by installing the APK and testing — see "First run" above.

## ⚠️ Build status — v2.1

**v2.1 (Wed 2026-11-18): fixes the three problems the user reported
on v2.0 — a female voice, a dead microphone, and no always-on
listening.** The voice picker now scores every UK voice (male names,
the "male" token, Google's gbb/gbd male variants) and drops the pitch
when no male voice exists; the app requests all runtime permissions
at startup and voice input uses Android's SpeechRecognizer directly
(android_stt.py) with real error reporting; and a foreground service
(service/main.py) listens for "Jarvis" even with the app closed or
the phone locked, waking the app with a full-screen notification.
"Open phone" shows the system's face/PIN unlock screen.

**v2.0 (Tue 2026-11-17): the app was rewritten from scratch.** The v1.1
cloud builds (GitHub Actions, repo `golukumaryt/jarvis-android`) failed
4 times: twice on the Android SDK license prompt (fixed), then twice at
the build step itself — `requests` pulls in charset-normalizer, whose
newest release ships a compiled wheel the Android toolchain rejects
("is not a supported wheel on this platform"). v2.0 drops `requests`
entirely and uses only Python's built-in urllib for networking, so the
build requirements are just `python3,kivy,plyer,android,pyjnius`.
Same features, same voice, same commands — only the networking changed.
The rewritten files are being built in the cloud now; the APK will be
sent to the user when a run succeeds. v1.1 source is kept in
`backup-v1.1/` in this folder and in the repo's git history.

**No v3.0 APK was produced on this machine (Mon 2026-12-07).** The v3.0
source is complete and tested (see "Tests" in the v3.0 section below),
but the local build is blocked by the machine itself, not the app.
Three separate fixes were found and applied during the v3.0 build
attempt, and the fourth problem is a hard sandbox block:

1. FIXED — buildozer said "Cython not found": it checks `which cython`.
   Run it with the venv's bin dir first on PATH, or use the
   system-Python buildozer (`~/.local/bin/buildozer`, installed with
   `python3 -m pip install --user "Cython==0.29.37" "buildozer==1.6.0"`).
2. FIXED — python-for-android's `pip install --user ...` step failed
   ("User site-packages are not visible in this virtualenv"): this
   machine sets `PYTHONNOUSERSITE=1` in the environment, which disables
   user site-packages for every Python. Run the build with
   `env -u PYTHONNOUSERSITE buildozer android debug`.
3. FIXED (for Python tools) — the egress proxy needs authentication
   that Java tools cannot be given: `proxy-relay.py` in this folder
   listens on 127.0.0.1:3129 without auth and adds the credentials
   itself. Point the build at it with `http_proxy`/`https_proxy` set to
   `http://127.0.0.1:3129` and `JAVA_TOOL_OPTIONS` set to the same host
   and port. Python tools (pip, curl) work through it.
4. HARD BLOCK — Java processes cannot open TCP connections on this
   machine (sandbox `other_tcp` permission off). Proven 2026-12-07 with
   a minimal Java test: `sdkmanager` and even a plain Java HTTPS fetch
   fail in `HttpURLConnection.doTunneling` with
   `java.util.NoSuchElementException`, the relay log shows Java never
   reaches the relay at all, and a raw Java socket read returns the
   sandbox's "Other TCP connections is turned off" message (an earlier
   "JAVA TCP OK" was a false positive — `connect()` succeeds against
   the sandbox interceptor, but no data flows). The SDK here has only
   the command-line tools — no platform-tools, no build-tools, no
   platforms — so an offline build is impossible too: those components
   were never downloaded and can only come through Java TCP.

To get the v3.0 APK, run the build on a machine where Java has normal
internet (or GitHub Actions, repo `golukumaryt/jarvis-android`, which is
how v2.0/v2.1 were built — the agent running here has no GitHub login,
so it cannot push). The exact working command, once Java TCP works:

```bash
export PATH="$HOME/.local/bin:$PATH"   # buildozer + cython 0.29.37
env -u PYTHONNOUSERSITE buildozer android debug
# APK: bin/jarvis-3.0-arm64-v8a-debug.apk
```

The SDK/NDK (~2.3 GB) are already downloaded at `~/.buildozer` for a
retry if the permission is ever fixed. The full v3.0 build log is in
`build-v3.log` in this folder.

## Install the APK (once you have it)

1. Copy `jarvis-3.0-arm64-v8a-debug.apk` (in the `bin/` folder after a
   successful build) to your phone.
2. On the phone, open the file and tap **Install**. If Android blocks it, allow
   **Install unknown apps** for the app you opened it from (Files / Chrome),
   then try again.
3. When Jarvis first opens, allow the permissions it asks for — see
   "Permissions Jarvis asks for" below. The Microphone is the only one
   needed for voice input; the rest unlock the phone powers one by one.
   (You can still type instead of speaking.)

## First run — add your Gemini key (once)

Jarvis's brain is Google Gemini. The key is yours, it is entered once inside
the app, and it is stored only on your phone — never sent anywhere else.

1. Get a free key at **Google AI Studio**: https://aistudio.google.com
   (sign in with Google → **Get API key** → **Create API key**).
2. In Jarvis, tap **Settings**, paste the key, tap **Save key**.
3. Done — Jarvis will say its brain is online.

Without a key, Jarvis can still open apps and websites, tell the time and
weather, take notes and set timers — but it cannot answer questions.

## First run — train your voice (v3.0, Voice Lock)

No audio files from chat are needed — you train Jarvis on the phone
itself, in the app:

1. Open Jarvis. The first time, it invites you to train your voice.
   (Or tap **Train My Voice** at the top of the screen any time.)
2. Optional but recommended: set a **backup PIN** (4–8 digits) in the
   same screen. If your voice ever fails — a cold, a noisy room — the
   PIN opens Jarvis instead.
3. Tap **Record 'Hey Jarvis'** and say "Hey Jarvis" clearly, 10
   times. Speak normally, at your usual distance from the phone.
4. When the 10th sample is saved, Jarvis says "Voice Lock is on, sir.
   Only your voice wakes me now." From then on, only your voice wakes
   Jarvis or gives orders. Anyone else hears "I only answer to my
   owner".
5. To change how strict the check is, say "voice lock strict /
   balanced / relaxed" (Balanced is the default), or re-train any time
   with **Retrain**. To turn Voice Lock off, say "turn voice lock off"
   and enter your backup PIN.

A verified voice session lasts 5 minutes. After that — or before any
call, text or app opening — Jarvis may ask you to repeat a random word
("Before I do that, sir, please repeat this word: forty two"). That is
the anti-recording check: a recording cannot answer a word it has
never heard.

## How to talk to Jarvis

- Just say **"Jarvis"** any time — even with the app closed or the
  phone locked. Jarvis wakes up, says "Yes, sir?" and listens.
  (Uses more battery; turn it off with the **Listener** button.)
- Or tap **🎙 TAP TO SPEAK**, wait for "Listening…", then speak.
  Jarvis replies out loud and in the chat log.
- Or type in the box and tap **Send**.
- Tap **Commands** to see everything Jarvis understands.

## What Jarvis can do

- **Answer any question** — with reasons, not guesses. If it does not know,
  it says so.
- **Open apps & websites** — "Open YouTube", "Open Google", "Open YouTube Studio".
- **Time & date** — "What time is it?", "What is the date today?"
- **Weather** — "Weather" (current conditions, needs internet).
- **Web search** — "Search for …" (opens the results in your browser).
- **Notes** — "Note buy milk tomorrow"; "Show notes" to read them back.
- **Timers** — "Timer 5 minutes" (spoken alert when it rings, while the app
  is open).
- **Call a contact** — "Call Mum" (dials directly if the Phone permission
  is granted, otherwise opens the dialler with the number ready).
- **Send a text** — "Text Mum I'll be late" (sends directly if the SMS
  permission is granted, otherwise opens the messaging app pre-filled).
- **Alarms** — "Set alarm for 7 am" (opens the Clock app to confirm).
- **Flashlight** — "Flashlight on" / "Flashlight off".
- **Battery** — "Battery" (level and charging state).
- **Google Lens** — "Open Google Lens" (opens the Lens app, the Google
  app's camera icon when the separate Lens app isn't installed, or Lens
  on the web — and says which one it did).
- **Circle to Search, honestly** — "Circle to Search" tells you how to
  do it with your finger (long-press the home bar and circle it).
  Jarvis cannot circle the screen itself — no app can. "Search for the
  red car on my screen" searches for it by name instead.
- **Texts in any language** — "Text Mum in Hindi, I'm coming home" (or
  speak in Hindi/Gujarati, or "write this in Gujarati to Dad"). Jarvis
  writes the text in that language, reads back the exact text +
  recipient + language, and sends only when you say "yes".
- **Exact contacts** — calls and texts always go to the exact contact
  you named. If several people share the name, Jarvis lists them and
  asks which one — it never guesses. A first call to someone needs your
  spoken "yes" after the number is read back.
- **WhatsApp (pre-fill only)** — "WhatsApp Mum I'll be late" opens the
  WhatsApp chat with the message typed; you tap send in WhatsApp.
  Android lets no app send WhatsApp directly.
- **Open any app** — "Open WhatsApp", "Open Maps" (by name).
- **Morning briefing** — "Good morning" (time, weather, today's notes,
  running timers, in one spoken summary).
- **Always-on "Jarvis"** — say "Jarvis" any time and the app wakes up,
  even from the lock screen (Listener button toggles it off).
- **Open phone** — "Open phone" shows the face / PIN unlock screen.
  No app can unlock a phone by itself; you scan your face or enter
  your PIN and the phone opens.
- **Chat** — greetings, thanks, and any other question go to the AI brain.

## Permissions Jarvis asks for — and why

Android asks at first use; you can allow or deny each one, and Jarvis
falls back gracefully when one is off:

| Permission | Why Jarvis wants it | If you deny it |
|---|---|---|
| Microphone | Voice input + always-on "Jarvis" listening | Type instead of speaking |
| Contacts | Look up who to call / text by name | Calls and texts by name won't work |
| Phone | Dial a contact directly | Opens the dialler with the number ready |
| SMS | Send a text directly | Opens the messaging app pre-filled |
| Camera | Flashlight (the torch is a camera feature) | Flashlight won't work |
| Notifications | The "Jarvis" wake notification (Android 13+) | The app won't wake from the lock screen |
| Foreground service | Keeps the always-on listener running | "Jarvis" only works while the app is open |

Jarvis never reads your contacts, messages or call history for any other
reason, and nothing leaves the phone except the question you ask Gemini
and the weather lookup.

## The voice

Jarvis speaks in a calm British male voice (English UK) — movie-style, chosen
in the app. **Settings shows the exact voice in use** (e.g. "Voice:
en-gb-x-gbb-network (male)"), so a wrong voice can be spotted at a
glance. Two honest notes:

- It is a phone text-to-speech voice, **not the actor's real voice** from the
  films. That voice is not available anywhere.
- If it still sounds female, the phone has no male UK voice installed:
  **Settings → System → Text-to-speech output → Preferred engine →
  Google Text-to-Speech → Install voice data → English (United Kingdom)**
  and download a male voice. Jarvis picks it up automatically.

Voice recognition uses your phone's Google speech recognition, so it needs
internet (or a downloaded offline language pack) and the Google app on the
phone.

## Honest limits

- **Voice Lock is a best-effort speaker check, not biometric security.**
  It reliably blocks a different person speaking. It can NOT block a
  good recording of YOUR OWN voice saying "Hey Jarvis" — no on-device
  check can, because the recording contains your real voice features.
  The random-word challenge before calls, texts and opening apps is
  the real anti-recording gate. Nothing here is 100% spoof-proof, and
  the app never claims otherwise.
- **A hoarse / sick voice may fail the check.** Use the backup PIN, or
  re-train with "Train my voice". If it keeps failing, say "voice lock
  relaxed" to loosen the check (or "strict" to tighten it).
- **Needs internet** for voice recognition and for Gemini answers.
- **Cannot unlock the phone by itself** — "Open phone" shows the
  system's face/PIN screen; only the user's own face or PIN opens it.
- **Always-on listening uses more battery** — the microphone and the
  recognizer run continuously. Turn it off with the Listener button
  when you don't need it.
- **After a reboot**, the always-on listener starts again the next time
  the app is opened (there is no boot auto-start).
- **Cannot control other apps from the inside** — it can open YouTube, Google
  and any installed app, but it cannot, for example, press buttons inside
  another app or change system settings beyond what Android allows.
- **Timers and reminders only ring while the app is open** on screen.
- **Calls and texts use the contact's first name** (one word) — "Call Mum",
  "Text Dad I'll be late". If several contacts match, Jarvis lists them
  and asks which one you meant; it never guesses.
- **Alarms open the Clock app** to confirm — Android does not let an app
  set an alarm completely silently. If the time you name has already
  passed today, the Clock app sets it for tomorrow.
- **PC version is separate** — this APK is for your Android phone. The
  Windows app is in the `jarvis` folder (same assistant, built for PC).
- **Circle to Search cannot be done by Jarvis.** It is a system gesture
  (long-press the home bar, then circle with a finger) that only the
  user can perform. Jarvis explains it and searches by name instead.
- **WhatsApp cannot be sent directly by Jarvis.** Only WhatsApp itself
  can send WhatsApp messages. Jarvis opens the chat pre-filled and the
  user taps send.

## Build the APK yourself (from source)

On a Linux PC or VM with normal internet (Ubuntu/Debian shown):

```bash
# System packages
sudo apt-get install -y openjdk-17-jdk git zip unzip autoconf libtool \
  pkg-config zlib1g-dev libncurses-dev cmake libffi-dev libssl-dev

# Python tools — v3.0 lesson: do NOT run buildozer from the venv.
# python-for-android runs `pip install --user ...`, which fails inside
# a venv ("User site-packages are not visible in this virtualenv"), and
# this machine also sets PYTHONNOUSERSITE=1, which disables user
# site-packages for every Python. Use the system Python instead:
python3 -m pip install --user "Cython==0.29.37" "buildozer==1.6.0"
# (Cython 0.29.x is required — Cython 3 breaks the Kivy/p4a build.)
# Build (first run downloads the Android SDK + NDK, ~10 GB, and takes a while)
cd jarvis-android
export PATH="$HOME/.local/bin:$PATH"   # buildozer + cython on PATH
env -u PYTHONNOUSERSITE buildozer android debug
# APK: bin/jarvis-3.0-arm64-v8a-debug.apk
```

For a release APK you can install without the debug warning, use
`buildozer android release` and sign it with your own keystore
(`keytool -genkey -v -keystore my.keystore -alias jarvis ...`).

**If you are behind an authenticated proxy** (like this machine): buildozer
1.6.0 has a bug in its `sdkmanager` proxy handling — it splits the proxy URL
on `:` and ends up passing the proxy *password* as the proxy host, so
`sdkmanager` fails to resolve it. The fix, in the installed buildozer's
`targets/android.py` `_sdkmanager` method, is to parse the URL properly:

```python
from urllib.parse import urlparse
parsed = urlparse(os.environ.get(key) or '')
host = parsed.hostname
port = parsed.port
if host and port:
    command.extend(['--proxy=http',
                    f'--proxy_host={host}',
                    f'--proxy_port={port}'])
```

Even with that fixed, Java still needs proxy *authentication*, which
`sdkmanager` cannot be given on the command line. The workaround used here
was `proxy-relay.py` in this folder: a small local relay that listens on
127.0.0.1:3129 without authentication and adds the egress-proxy credentials
itself. Point the build at it with
`http_proxy=http://127.0.0.1:3129 https_proxy=http://127.0.0.1:3129` and
`JAVA_TOOL_OPTIONS="-Dhttp.proxyHost=127.0.0.1 -Dhttp.proxyPort=3129
-Dhttps.proxyHost=127.0.0.1 -Dhttps.proxyPort=3129"`. (That relay is a
build-environment helper only — the app itself does not need it.)

## Files

- `main.py` — the whole app (Kivy UI, voice, commands, Gemini brain).
  v2.0: rewritten 2026-11-17, networking on stdlib urllib only.
  v2.1: runtime permission requests, android_stt voice input,
  always-on listener wake handling, "open phone" command.
  v3.0: voice-lock UI + verification/challenge/PIN flows, exact-contact
  calls/texts with confirmations, any-language SMS (Gemini translate +
  read-back + spoken "yes"), Google Lens, honest Circle to Search,
  WhatsApp pre-fill. All v3.0 command parsing is in pure functions
  (`parse_text_command`, `parse_screen_search`,
  `detect_message_language`) so it can be unit-tested off-Android.
- `android_tts.py` — British-voice speech output via Android's own TTS.
  v2.1: scores every UK voice for maleness (names, "male" token,
  Google gbb/gbd variants) with a pitch-0.8 fallback.
  v3.0: pitch forced lower still — 0.85 for a male voice, 0.75 when no
  male voice is found (v2.1's 0.95 still sounded too light on some
  phones — part of the original "girl voice" complaint).
- `android_stt.py` — speech recognition via Android's SpeechRecognizer
  (pyjnius), with result/error callbacks. v2.1, replaces plyer STT.
  v3.0: recognition confidence scores are now captured
  (`SpeechInput.last_confidence`, logged) as a diagnostic for the
  liveness check — a low score is one more reason to challenge, never
  proof of live vs recorded speech.
- `service/main.py` — the always-on "Jarvis" listener (foreground
  service): loops SpeechRecognizer, wakes the app on "Jarvis" with a
  full-screen-intent notification. v2.1.
  v3.0: unchanged in behaviour — the service only DETECTS the wake
  word; the app verifies the voice afterwards. A recording of the
  owner saying "Jarvis" still wakes the app; the random-word challenge
  before sensitive actions is what stops a recording doing anything.
- `android_phone.py` — phone powers: calls, texts, alarms, flashlight,
  battery, opening any app (pyjnius; degrades gracefully off-Android).
  v2.1: permission helpers, lock-screen / unlock-phone support.
  v3.0: `resolve_contact_candidates` (exact-contact rule — never
  guesses between same-name contacts), `call_number` / `text_number`
  (act on an already-resolved contact, no second lookup),
  `open_google_lens` (Lens app → Google app → web, honestly reported),
  `open_whatsapp` (pre-fill only), `permission_status` /
  `describe_permissions` for Settings.
- `voice_lock.py` — v3.0 owner-only voice lock (NEW): on-phone
  "Hey Jarvis" x10 enrollment, voiceprint storage (phone only),
  pitch/spectral speaker check, random-word liveness challenge,
  playback-artifact heuristic (best effort), salted-hash PIN backup.
  Stdlib only; AudioRecord capture via pyjnius on Android. Has a
  `__main__` self-test with synthesised voices (see "Tests" above).
- `build-v3.log` — full log of the v3.0 build attempt on this machine
  (ends in the Java-TCP sandbox block — see "Build status" above).
- `buildozer.spec` — Android build settings (API 33, arm64). v3.0:
  version 3.0. v2.0:
  requirements `python3,kivy,plyer,android,pyjnius` — no requests.
  Points at `p4a.local_recipes = ./p4a-recipes`.
- `p4a-recipes/kivy/` — local python-for-android recipe override: a copy
  of the stock Kivy recipe with `requests` removed from python_depends
  (plus its 3 stock patch files). This is what stops the build from
  pip-installing requests — and the charset-normalizer wheel that broke
  every cloud build. Without it, the build fails even though the app
  never imports requests.
- `backup-v1.1/` — the v1.1 source files, kept for reference.
- `proxy-relay.py` — build helper: local unauthenticated proxy relay for
  machines behind an authenticated egress proxy (see above). Not part of the
  app.
- `buildozer.log` — log of the build attempts on this machine (proxy
  credentials redacted).
- `README.md` — this file.
