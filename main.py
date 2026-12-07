# J.A.R.V.I.S. — Android voice assistant (Kivy) — v3.0, 2026-12-07
# ---------------------------------------------------------------------------
# Talk by voice, it talks back, answers questions with the Google Gemini
# API and runs tasks on the phone.
#
# v3.0 — SECURE, VOICE-LOCKED (user order, 2026-12-07: "Phone first"):
#   1. VOICE LOCK (voice_lock.py). First-run "Train my voice" records
#      "Hey Jarvis" 10 times ON THE PHONE (no audio ever leaves the
#      phone). After that the wake word and commands are accepted only
#      from the owner's voice. Other voices get "I only answer to my
#      owner". A PIN is the backup for when the voice fails.
#   2. ANTI-RECORDING / LIVENESS. A random challenge word/number must
#      be repeated before sensitive actions and after idle time — a
#      fixed recording cannot answer a random challenge. A
#      best-effort playback-artifact check only ever triggers an
#      extra challenge, never a block. The app NEVER claims to be
#      100% spoof-proof: no phone app can be, against a perfect
#      recording of the owner on a good speaker.
#   3. EXACT CONTACTS. Calls/texts look up the named contact; exactly
#      one match = that contact; several same-name matches = Jarvis
#      lists them and asks which one — it NEVER guesses. Calls to a
#      contact never called before, and any ambiguous contact, need a
#      spoken "yes" first.
#   4. MESSAGES IN ANY LANGUAGE. "Text Mum in Hindi, I'm coming home"
#      (or speak in Hindi/Gujarati) — Gemini composes/translates the
#      SMS into that language, Jarvis reads back the exact text +
#      recipient + language, and only sends on a spoken "yes".
#      WhatsApp is pre-fill only: Android lets no app send WhatsApp
#      directly, so Jarvis opens WhatsApp with the message typed and
#      the user taps send.
#   5. Voice is forced deeper (android_tts pitch 0.85 male / 0.75
#      fallback) and STT confidence is now logged (android_stt) —
#      the two remaining v2.0 complaints (girl voice, dead mic) are
#      covered by the v2.1 fixes plus these.
#
# v2.1 fixes three user-reported problems:
#   1. GIRL VOICE — android_tts now scores every UK voice (male names,
#      "male" token, Google gbb/gbd male variants) and drops the pitch
#      to 0.8 when no male voice can be found.
#   2. MICROPHONE DEAD — v2.0 never requested the RECORD_AUDIO runtime
#      permission (declared in the manifest only), so the mic silently
#      did nothing. The app now requests all runtime permissions at
#      startup and before listening. Voice input now uses android_stt
#      (SpeechRecognizer via pyjnius) with real error reporting,
#      falling back to plyer STT only if it is unavailable.
#   3. ALWAYS-ON "JARVIS" — a foreground service (service/main.py)
#      listens continuously for "Jarvis", even with the app closed or
#      the phone locked, and wakes the app with a full-screen-intent
#      notification. "Open phone" shows the system's face/PIN unlock
#      screen (no app can unlock the phone by itself).
#
# v2.0 rewrite: the v1.x build kept failing in the cloud because the
# `requests` library pulls in charset-normalizer, whose newest release
# ships a compiled wheel the Android toolchain rejects. This version
# drops `requests` entirely — ALL network calls use Python's built-in
# urllib (standard library, nothing to install), so the build only needs
# python3, kivy, plyer, android and pyjnius. Same features, same voice,
# same commands — only the networking changed.
#
# Brain: Google Gemini (gemini-2.0-flash, fallback gemini-1.5-flash).
# The API key is entered once inside the app and stored only on the phone
# (app private storage). No key is ever baked into this source.
#
# Voice in:  android_stt (SpeechRecognizer via pyjnius), plyer STT fallback.
# Voice out: custom Android TTS via pyjnius (Locale.UK, male voice
#            picked by scoring; pitch 0.85 / 0.75 fallback) so Jarvis sounds
#            British and calm, movie-style. Falls back to plyer TTS on
#            any other platform. NOTE: the voice is a system
#            text-to-speech voice, NOT the actor's real voice from the
#            films.

import json
import math
import os
import random
import re
import ssl
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from datetime import datetime

from kivy.app import App
from kivy.clock import Clock
from kivy.core.window import Window
from kivy.graphics import Color, Ellipse, Line, Rectangle
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.gridlayout import GridLayout
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

try:
    from plyer import stt as plyer_stt
    from plyer import tts as plyer_tts
    HAVE_PLYER = True
except Exception:
    HAVE_PLYER = False
    plyer_stt = None
    plyer_tts = None

try:
    import android_tts
    HAVE_ANDROID_TTS = android_tts.available()
except Exception:
    HAVE_ANDROID_TTS = False
    android_tts = None

try:
    import android_stt
    HAVE_ANDROID_STT = android_stt.available()
except Exception:
    HAVE_ANDROID_STT = False
    android_stt = None

try:
    import android_phone
    HAVE_ANDROID_PHONE = android_phone.available()
except Exception:
    HAVE_ANDROID_PHONE = False
    android_phone = None

try:
    import voice_lock
    HAVE_VOICE_LOCK = True
except Exception:
    HAVE_VOICE_LOCK = False
    voice_lock = None

# ---------------------------------------------------------------- constants

APP_TITLE = "J.A.R.V.I.S."
APP_VERSION = "3.0"
BG_COLOR = (0.016, 0.027, 0.05, 1)
CYAN = (0.21, 0.88, 1.0, 1)
CYAN_DIM = (0.13, 0.55, 0.68, 1)
TEXT_COLOR = (0.88, 0.93, 0.96, 1)
MUTED_COLOR = (0.62, 0.70, 0.78, 1)
USER_AGENT = "JARVIS-Android/3.0"

# A verified voice session lasts this long before Jarvis asks for the
# voice / challenge again (sensitive actions always re-check).
VOICE_SESSION_SECS = 300
VOICE_FAILS_BEFORE_PIN = 3

SYSTEM_PROMPT = (
    "You are J.A.R.V.I.S., a calm, precise, courteous British AI assistant in the "
    "style of a movie AI butler. Address the user as 'sir'. Give short, accurate "
    "answers — no rambling, no filler. If you do not know something, say so plainly "
    "instead of guessing. Keep every reply under about 80 words unless the user "
    "asks for detail."
)

GEMINI_MODELS = ["gemini-2.0-flash", "gemini-1.5-flash"]

COMMANDS_TEXT = (
    "Say or type any of these — or just ask me anything:\n\n"
    "• 'Open YouTube' / 'Open Google' / 'Open YouTube Studio'\n"
    "• 'Open Google Lens' — opens Lens, or the Google app's camera\n"
    "  icon when the separate Lens app isn't installed\n"
    "• 'Circle to Search' — I tell you how to do it with your finger\n"
    "  (long-press the home bar and circle it). I can't circle the\n"
    "  screen myself — no app can. Say 'search for the red car on\n"
    "  my screen' and I'll search for it by name instead.\n"
    "• 'What time is it?' / 'What is the date today?'\n"
    "• 'Weather' — current conditions where you are\n"
    "• 'Search for ...' — web search, opens results\n"
    "• 'Note ...' — save a note ('Show notes' to read them)\n"
    "• 'Timer 5 minutes' — spoken alert when it rings\n"
    "• 'Call Mum' — call a contact by name. If several people share\n"
    "  the name, I list them and ask which one — I never guess. A\n"
    "  first call to someone needs your spoken 'yes' first.\n"
    "• 'Text Mum I'll be late' — send a text to a contact\n"
    "• 'Text Mum in Hindi, I'm coming home' — I write the text in\n"
    "  Hindi (or Gujarati, or any language you name), read it back\n"
    "  to you, and send it only when you say 'yes'.\n"
    "• 'WhatsApp Mum I'll be late' — opens WhatsApp with the message\n"
    "  typed for you to send (Android lets no app send WhatsApp\n"
    "  directly, so you tap send in WhatsApp).\n"
    "• 'Set alarm for 7 am' — alarm in the Clock app\n"
    "• 'Flashlight on' / 'Flashlight off'\n"
    "• 'Battery' — battery level and charging state\n"
    "• 'Open WhatsApp' — open any installed app by name\n"
    "• 'Open phone' — shows the face / PIN unlock screen\n"
    "• 'Good morning' — briefing: time, weather, today's notes, timers\n"
    "• Anything else — I answer with my AI brain\n\n"
    "VOICE LOCK (v3.0): only your voice wakes me. Train it once with\n"
    "'Train my voice' — say 'Hey Jarvis' 10 times on this phone.\n"
    "Before calls, texts and opening apps I may ask you to repeat a\n"
    "random word, so a recording cannot pretend to be you. If my\n"
    "voice check ever fails, your backup PIN opens me instead.\n\n"
    "Always-on: just say 'Jarvis' any time — even with the app closed\n"
    "or the phone locked — and I wake up and listen. (Uses more\n"
    "battery; turn it off with the Listener button below.)\n\n"
    "Tip: tap the microphone and speak, or type below."
)


# ---------------------------------------------------------------- storage

def data_dir():
    """Private app storage directory (works on Android and on desktop)."""
    try:
        app = App.get_running_app()
        if app is not None:
            return app.user_data_dir
    except Exception:
        pass
    return os.path.join(os.path.expanduser("~"), ".jarvis")


def config_path():
    return os.path.join(data_dir(), "jarvis_config.json")


def notes_path():
    return os.path.join(data_dir(), "notes.txt")


def load_config():
    try:
        with open(config_path(), "r", encoding="utf-8") as f:
            cfg = json.load(f)
        if isinstance(cfg, dict):
            return cfg
    except Exception:
        pass
    return {}


def save_config(cfg):
    try:
        os.makedirs(data_dir(), exist_ok=True)
        with open(config_path(), "w", encoding="utf-8") as f:
            json.dump(cfg, f)
        return True
    except Exception:
        return False


# ---------------------------------------------------------------- networking (stdlib only — no requests)

def _http_post_json(url, payload, timeout=30):
    """POST a JSON body, return (status_code, parsed_json_or_None).

    Raises urllib.error.URLError on network failure.
    """
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Content-Type": "application/json",
                 "User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        try:
            data = json.loads(e.read().decode("utf-8"))
        except Exception:
            data = None
        return e.code, data


def _http_get_text(url, timeout=10):
    """GET a URL, return the response text, or None on any failure."""
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status == 200:
                return resp.read().decode("utf-8").strip()
    except Exception:
        pass
    return None


def ask_gemini(question, api_key):
    """Ask Gemini. Returns (reply_text, error_code or None).

    error_code is 'key' (bad/missing key) or 'net' (network/API failure).
    """
    prompt = SYSTEM_PROMPT + "\n\nUser: " + question + "\nJ.A.R.V.I.S.:"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.7, "maxOutputTokens": 350},
    }
    for model in GEMINI_MODELS:
        try:
            url = (
                "https://generativelanguage.googleapis.com/v1beta/models/"
                + model + ":generateContent?key=" + api_key
            )
            status, data = _http_post_json(url, payload, timeout=30)
        except Exception:
            continue  # network error — try the next model, then report 'net'
        if status == 200 and data:
            try:
                parts = data["candidates"][0]["content"]["parts"]
                text = "".join(p.get("text", "") for p in parts).strip()
            except Exception:
                text = ""
            if text:
                return text, None
            return None, "net"
        if status == 404:
            continue  # model unavailable — try the next model
        if status in (400, 401, 403):
            # Our request body is fixed and valid, so a 4xx here means
            # the API key is missing, wrong or expired.
            return None, "key"
        # 429 / 5xx: transient — try the next model, then report 'net'.
    return None, "net"


def open_url(url):
    """Open a URL in the phone's browser (Android Intent if possible)."""
    try:
        from jnius import autoclass
        Intent = autoclass("android.content.Intent")
        Uri = autoclass("android.net.Uri")
        PythonActivity = autoclass("org.kivy.android.PythonActivity")
        intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
        PythonActivity.mActivity.startActivity(intent)
        return True
    except Exception:
        pass
    try:
        webbrowser.open(url)
        return True
    except Exception:
        return False


def get_weather():
    """Short current-weather line from wttr.in, or None on failure."""
    text = _http_get_text("https://wttr.in/?format=%C+%t", timeout=10)
    if text:
        return "Current weather: " + text + "."
    return None


# ------------------------------------------------- languages (v3.0, SMS)

# Languages Jarvis can write a text message in. The key is the word
# the user says ("hindi", "gujarati", ...); the value is the name
# Gemini is asked to write in.
SMS_LANGUAGES = {
    "hindi": "Hindi",
    "gujarati": "Gujarati",
    "english": "English",
    "marathi": "Marathi",
    "punjabi": "Punjabi",
    "bengali": "Bengali",
    "tamil": "Tamil",
    "telugu": "Telugu",
    "urdu": "Urdu",
    "spanish": "Spanish",
    "french": "French",
}


def detect_message_language(text):
    """Guess the language of a spoken/typed message.

    Devanagari script (U+0900–U+097F) = Hindi (or Marathi — Hindi is
    the user's language, so Hindi wins). Gujarati script
    (U+0A80–U+0AFF) = Gujarati. Otherwise English. Returns the
    language name, or None when nothing can be detected."""
    for ch in text:
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F:
            return "Hindi"
        if 0x0A80 <= cp <= 0x0AFF:
            return "Gujarati"
    return None


def translate_with_gemini(text, target_language, api_key):
    """Compose/translate a message into `target_language` with the
    Gemini brain. Returns (translated_text, error_code_or_None).
    Runs on a worker thread — never call it on the UI thread."""
    if target_language.lower() == "english":
        return text, None
    prompt = (
        "Translate the following message into %s. Reply with ONLY the "
        "translated message, nothing else — no quotes, no explanation, "
        "no English. Keep the meaning and the friendly tone exactly. "
        "If the message is already in %s, reply with it unchanged.\n\n"
        "Message: %s" % (target_language, target_language, text)
    )
    return ask_gemini(prompt, api_key)


def parse_text_command(text):
    """Parse a text-message command into a dict, or None when the text
    is not a text command at all.

    Understands (name = one word, the contact's first name):
      "Text Mum in Hindi, I'm coming home"
      "Text Mum in Hindi"            (body asked for next)
      "Text Mum I'll be late"
      "Write this in Gujarati to Dad, I'm coming home"
      "Message Dad in Gujarati I'll be late"
    Returns {"name":, "language": (e.g. "Hindi" or None),
    "body": (or None)}. Pure function — no Android, no network — so
    it can be unit-tested on a desktop."""
    raw = (text or "").strip()
    m = re.match(r"(?i)^write (?:this|it) in ([A-Za-z]+) to ([^\s,]+)"
                 r"(?:[,:]?\s+(.+))?$", raw)
    if m:
        lang = SMS_LANGUAGES.get(m.group(1).lower(), m.group(1).capitalize())
        return {"name": m.group(2), "language": lang,
                "body": (m.group(3) or "").strip() or None}
    m = re.match(r"(?i)^(?:text|message)\s+([^\s,]+)\s+in\s+([A-Za-z]+)"
                 r"(?:[,:]?\s+(.+))?$", raw)
    if m:
        lang = SMS_LANGUAGES.get(m.group(2).lower(), m.group(2).capitalize())
        return {"name": m.group(1), "language": lang,
                "body": (m.group(3) or "").strip() or None}
    m = re.match(r"(?i)^(?:text|message)\s+([^\s,]+)(?:\s+(.+))?$", raw)
    if m:
        return {"name": m.group(1), "language": None,
                "body": (m.group(2) or "").strip() or None}
    return None


# ------------------------------------------------------- circle to search
# v3.0 — honest Circle to Search handling. Jarvis CANNOT draw a circle
# on the screen or simulate the finger-circling gesture: that is a
# system gesture (long-press the home bar) that only the user can do
# with their finger. The closest honest alternative is (a) telling
# the user how to trigger it, and (b) searching by name instead —
# "search for the red car on my screen" does a web/image search for
# it, and Lens can point the camera at it.

CIRCLE_TO_SEARCH_TEXT = (
    "I can't draw the circle for you, sir — Circle to Search is a "
    "system gesture only you can do with your finger: long-press the "
    "home bar at the bottom of the screen, then circle what you see. "
    "I can't press the screen for you. But if you tell me what you "
    "see — say 'search for the red car on my screen' — I will search "
    "the web for it, or say 'open Google Lens' and point the camera "
    "at it.")


def parse_screen_search(text):
    """'search for the red car on my screen' -> 'the red car'.
    Returns the thing to search for, or None when the text is not a
    search-my-screen command. Pure function — unit-testable."""
    m = re.search(r"(?i)search (?:for )?(.*?) on (?:my|the) screen\s*$",
                  (text or "").strip())
    if m and m.group(1).strip():
        return m.group(1).strip()
    return None


# ---------------------------------------------------------------- HUD widgets

class Reactor(Widget):
    """Glowing arc-reactor ring with a rotating arc and a pulsing core."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.arc_angle = 0.0
        self.pulse = 0.0
        self.energy = 0.35  # 0..1, rises while listening/speaking
        with self.canvas:
            Color(0.08, 0.32, 0.48, 1)
            self.outer = Line(width=2)
            Color(0.21, 0.88, 1.0, 0.9)
            self.ring = Line(width=3)
            Color(0.21, 0.88, 1.0, 0.55)
            self.arc1 = Line(width=5)
            Color(0.21, 0.88, 1.0, 0.3)
            self.arc2 = Line(width=5)
            Color(0.45, 0.95, 1.0, 0.4)
            self.core = Ellipse()
        self.bind(pos=self._redraw, size=self._redraw)
        Clock.schedule_interval(self._tick, 0.05)

    def _tick(self, dt):
        self.arc_angle = (self.arc_angle + dt * 55) % 360
        self.pulse += dt
        self._redraw()

    def _redraw(self, *args):
        cx, cy = self.center
        r = min(self.width, self.height) * 0.44
        if r <= 0:
            return
        self.outer.circle = (cx, cy, r)
        self.ring.circle = (cx, cy, r * 0.8)
        a = self.arc_angle
        self.arc1.circle = (cx, cy, r * 0.92, a, a + 70)
        self.arc2.circle = (cx, cy, r * 0.92, a + 180, a + 235)
        glow = 1 + 0.10 * math.sin(self.pulse * 2.2) + 0.35 * self.energy
        cr = r * 0.42 * glow
        cr = min(cr, r * 0.62)
        self.core.pos = (cx - cr, cy - cr)
        self.core.size = (cr * 2, cr * 2)


class Waveform(Widget):
    """Row of bars that dance while Jarvis listens or speaks."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.level = 0.05
        self.bars = 28
        self._heights = [0.15] * self.bars
        self._phase = 0.0
        with self.canvas:
            self._color = Color(0.21, 0.88, 1.0, 0.9)
            self._rects = [Rectangle(pos=(0, 0), size=(1, 1)) for _ in range(self.bars)]
        self.bind(pos=self._redraw, size=self._redraw)
        Clock.schedule_interval(self._tick, 0.09)

    def _tick(self, dt):
        self._phase += dt
        for i in range(self.bars):
            wave = 0.5 + 0.5 * math.sin(self._phase * 6 + i * 0.7)
            target = 0.12 + self.level * (0.25 + 0.75 * wave) * random.uniform(0.7, 1.0)
            self._heights[i] += (target - self._heights[i]) * 0.45
        self._redraw()

    def _redraw(self, *args):
        w = self.width
        h = self.height
        if w <= 0 or h <= 0:
            return
        bw = w / self.bars
        for i, rect in enumerate(self._rects):
            bh = max(2, self._heights[i] * h)
            rect.pos = (self.x + i * bw + 1, self.y + (h - bh) / 2)
            rect.size = (bw - 2, bh)


# ---------------------------------------------------------------- popups

def text_popup(title, body, input_hint=None, on_save=None, save_label="Save"):
    """Generic popup. If input_hint is given, shows a TextInput + save button."""
    content = BoxLayout(orientation="vertical", spacing=10, padding=10)
    content.add_widget(Label(text=body, color=TEXT_COLOR, halign="left",
                             valign="top", text_size=(None, None),
                             size_hint_y=None, height=120))
    ti = None
    if input_hint is not None:
        ti = TextInput(hint_text=input_hint, multiline=False,
                       password=(input_hint.lower().find("key") >= 0),
                       size_hint_y=None, height=44,
                       background_color=(0.08, 0.12, 0.2, 1),
                       foreground_color=TEXT_COLOR)
        content.add_widget(ti)
    btns = BoxLayout(size_hint_y=None, height=48, spacing=10)
    close_btn = Button(text="Close", background_color=(0.15, 0.2, 0.3, 1))
    btns.add_widget(close_btn)
    popup = Popup(title=title, content=content, size_hint=(0.92, 0.62),
                  background_color=(0.03, 0.05, 0.09, 1))
    close_btn.bind(on_release=popup.dismiss)
    if on_save is not None and ti is not None:
        save_btn = Button(text=save_label, background_color=(0.1, 0.5, 0.65, 1))
        btns.add_widget(save_btn)

        def _save(*args):
            on_save(ti.text.strip())
            popup.dismiss()

        save_btn.bind(on_release=_save)
    content.add_widget(btns)
    popup.open()
    return popup


# ---------------------------------------------------------------- the app

class JarvisApp(App):
    title = APP_TITLE
    api_key = ""
    config = {}
    listening = False
    _stt_timer = None
    _stt_elapsed = 0
    _stt = None
    _stt_timeout_ev = None
    _wake_pause_path = None
    listener_btn = None
    _timers = []
    _timer_info = []
    # v3.0 — voice lock + pending confirmations.
    voice_lock = None          # voice_lock.VoiceLock, or None off-Android
    voice_verified_until = 0.0  # time.time() until which voice is trusted
    voice_fails = 0            # consecutive failed voice checks
    _pending = None            # dict: one outstanding "say yes" action
    _challenge = None          # (word, answers, on_ok) while challenging
    _enroll_count = 0          # samples recorded in this training run

    def build(self):
        Window.clearcolor = BG_COLOR
        self.config = load_config()
        self.api_key = self.config.get("gemini_key", "")
        self.listening = False
        self._stt_timer = None
        self._stt = None
        self._stt_timeout_ev = None
        self._wake_pause_path = None
        self._timers = []
        self._timer_info = []
        self.voice_verified_until = 0.0
        self.voice_fails = 0
        self._pending = None
        self._challenge = None
        self._enroll_count = 0
        # v3.0: load the owner's voiceprint (stored only on this phone).
        if HAVE_VOICE_LOCK and voice_lock is not None:
            try:
                self.voice_lock = voice_lock.VoiceLock(data_dir())
            except Exception:
                self.voice_lock = None

        # v2.1: ask for every runtime permission up front. v2.0 never
        # asked at all — the microphone (and other powers) were declared
        # in the manifest but never granted, so they silently did
        # nothing. Android only prompts for the ones not yet granted.
        if android_phone is not None:
            try:
                android_phone.request_all_permissions()
            except Exception:
                pass
            # Let Jarvis appear above the lock screen when woken by
            # the always-on listener.
            try:
                android_phone.show_over_lock_screen()
            except Exception:
                pass

        root = BoxLayout(orientation="vertical", spacing=6, padding=10)

        # status line
        self.status_label = Label(text="J.A.R.V.I.S. — Online. At your service, sir.",
                                  color=CYAN, size_hint_y=None, height=28,
                                  font_size=15)
        root.add_widget(self.status_label)

        # v3.0 — Voice Lock status row: shows whether only the owner's
        # voice is accepted, and opens training. Tapping it is the way
        # the owner trains Jarvis on the phone itself.
        lock_row = BoxLayout(size_hint_y=None, height=40, spacing=8)
        lock_text = "Voice Lock: OFF"
        try:
            if self.voice_lock is not None:
                lock_text = self.voice_lock.status_text()
        except Exception:
            pass
        self.voicelock_label = Label(text=lock_text, color=MUTED_COLOR,
                                     size_hint_x=0.62, font_size=13,
                                     halign="left", valign="middle")
        self.voicelock_label.bind(size=self.voicelock_label.setter("text_size"))
        train_btn = Button(text="🎙 Train My Voice", size_hint_x=0.38,
                           background_color=(0.08, 0.45, 0.62, 1))
        train_btn.bind(on_release=self.show_voice_training)
        lock_row.add_widget(self.voicelock_label)
        lock_row.add_widget(train_btn)
        root.add_widget(lock_row)

        # reactor
        self.reactor = Reactor(size_hint_y=0.42)
        root.add_widget(self.reactor)

        # waveform
        self.wave = Waveform(size_hint_y=None, height=44)
        root.add_widget(self.wave)

        # chat log
        self.chat_layout = GridLayout(cols=1, spacing=6, size_hint_y=None,
                                      padding=4)
        self.chat_layout.bind(minimum_height=self.chat_layout.setter("height"))
        scroll = ScrollView(size_hint_y=1, do_scroll_x=False)
        scroll.add_widget(self.chat_layout)
        self.chat_scroll = scroll
        root.add_widget(scroll)

        # typed input row
        input_row = BoxLayout(size_hint_y=None, height=48, spacing=8)
        self.text_input = TextInput(hint_text="Type to Jarvis…", multiline=False,
                                    background_color=(0.08, 0.12, 0.2, 1),
                                    foreground_color=TEXT_COLOR)
        self.text_input.bind(on_text_validate=self.on_send_text)
        send_btn = Button(text="Send", size_hint_x=None, width=80,
                          background_color=(0.1, 0.5, 0.65, 1))
        send_btn.bind(on_release=self.on_send_text)
        input_row.add_widget(self.text_input)
        input_row.add_widget(send_btn)
        root.add_widget(input_row)

        # mic button
        mic_btn = Button(text="🎙  TAP TO SPEAK", size_hint_y=None, height=62,
                         font_size=18, background_color=(0.08, 0.45, 0.62, 1))
        mic_btn.bind(on_release=self.on_mic)
        root.add_widget(mic_btn)

        # bottom buttons
        bottom = BoxLayout(size_hint_y=None, height=48, spacing=8)
        for label, fn in (("Commands", self.show_commands),
                          ("Notes", self.show_notes),
                          ("Settings", self.show_settings)):
            b = Button(text=label, background_color=(0.15, 0.2, 0.3, 1))
            b.bind(on_release=fn)
            bottom.add_widget(b)
        # Always-on listener toggle (v2.1): the foreground service
        # that wakes on "Jarvis". Default ON.
        self.listener_btn = Button(
            text=("Listener: ON" if self.config.get("listener_on", True)
                  else "Listener: OFF"),
            background_color=(0.15, 0.2, 0.3, 1))
        self.listener_btn.bind(on_release=self.toggle_listener)
        bottom.add_widget(self.listener_btn)
        root.add_widget(bottom)

        self.add_message("JARVIS",
                         "Good day, sir. Jarvis at your service. "
                         "Tap the microphone and speak, or type below.")
        if not self.api_key:
            Clock.schedule_once(lambda dt: self.show_settings(first_run=True), 1.0)
        # v3.0: on first run, invite the owner to train the voice lock
        # (once — the flag stops it nagging on every start). Training
        # happens on the phone itself; no audio is ever uploaded.
        try:
            if (self.voice_lock is not None and not self.voice_lock.enrolled
                    and not self.config.get("voicelock_prompted")):
                self.config["voicelock_prompted"] = True
                save_config(self.config)
                Clock.schedule_once(
                    lambda dt: self.show_voice_training(first_run=True), 2.5)
        except Exception:
            pass
        # v2.1: watch for wake-ups from the always-on listener service.
        Clock.schedule_interval(self._check_wake_flag, 1.0)
        if self.config.get("listener_on", True):
            self._start_listener_service()
        return root

    # ------------------------------------------------------------ chat UI

    def set_status(self, text):
        self.status_label.text = text

    def add_message(self, who, text):
        color = "[color=33ddff]" if who == "JARVIS" else "[color=9fb3c8]"
        lbl = Label(text=color + who + ":[/color]  " + text,
                    markup=True, color=TEXT_COLOR, halign="left",
                    valign="top", text_size=(Window.width - 40, None),
                    size_hint_y=None)
        lbl.bind(texture_size=lambda inst, val: setattr(inst, "height", val[1] + 8))
        self.chat_layout.add_widget(lbl)
        Clock.schedule_once(lambda dt: self._scroll_bottom(), 0.05)

    def _scroll_bottom(self):
        try:
            self.chat_scroll.scroll_y = 0
        except Exception:
            pass

    # ------------------------------------------------------------ voice out

    def speak(self, text):
        """Show the reply and speak it aloud."""
        self.add_message("JARVIS", text)
        self.set_status("Speaking…")
        self.reactor.energy = 1.0
        self.wave.level = 0.9
        if HAVE_ANDROID_TTS and android_tts is not None:
            try:
                android_tts.speak(text)
            except Exception:
                self._plyer_speak(text)
        elif HAVE_PLYER and plyer_tts is not None:
            self._plyer_speak(text)
        secs = max(2.0, len(text) / 14.0)
        Clock.schedule_once(self._speak_done, secs)

    def _plyer_speak(self, text):
        try:
            plyer_tts.speak(text)
        except Exception:
            pass

    def _speak_done(self, dt):
        self.set_status("Ready, sir.")
        self.reactor.energy = 0.35
        self.wave.level = 0.05

    # ------------------------------------------------------------ voice in

    def on_mic(self, *args):
        if self.listening:
            self.stop_listening()
            return
        # v2.1: the runtime permission must be granted before the
        # recognizer can open the mic — v2.0 never asked, so tapping
        # the microphone silently did nothing.
        if android_phone is not None:
            try:
                if not android_phone.has_permission("RECORD_AUDIO"):
                    android_phone.request_permission("RECORD_AUDIO")
                    self.speak("I've asked for the microphone permission, "
                               "sir — please allow it, then tap the "
                               "microphone again.")
                    return
            except Exception:
                pass
        # v3.0: the voice lock checks the owner first (once per
        # session); without it, anyone holding the phone could talk
        # to Jarvis.
        self._verify_voice_then(self._start_listening, "listen")

    def _start_listening(self):
        """Begin one voice input. Prefers android_stt (SpeechRecognizer
        with real error reporting); falls back to plyer STT."""
        # Pause the always-on service while the app has the mic, or
        # the two recognizers fight over it.
        self._pause_listener_service()
        self.listening = True
        self._stt_elapsed = 0
        self.set_status("Listening… speak now, sir.")
        self.reactor.energy = 0.85
        self.wave.level = 0.8
        if self._try_android_stt():
            return
        self._try_plyer_stt()

    def _try_android_stt(self):
        """Start listening via android_stt. Returns True if listening
        started (result/error arrive through the callbacks)."""
        if not HAVE_ANDROID_STT or android_stt is None:
            return False
        activity = None
        try:
            activity = android_phone.activity() if android_phone else None
        except Exception:
            activity = None
        if activity is None:
            return False
        try:
            if not android_stt.recognition_available(activity):
                return False
        except Exception:
            return False
        if self._stt is None:
            try:
                self._stt = android_stt.SpeechInput(activity)
            except Exception:
                return False
        self._stt_timeout_ev = Clock.schedule_once(self._on_stt_timeout, 12)
        try:
            started = self._stt.start(self._on_stt_result,
                                      self._on_stt_error)
        except Exception:
            started = False
        if not started:
            if self._stt_timeout_ev is not None:
                try:
                    self._stt_timeout_ev.cancel()
                except Exception:
                    pass
                self._stt_timeout_ev = None
            return False
        return True

    def _cancel_stt_timeout(self):
        if self._stt_timeout_ev is not None:
            try:
                self._stt_timeout_ev.cancel()
            except Exception:
                pass
            self._stt_timeout_ev = None

    def _on_stt_result(self, text):
        self._cancel_stt_timeout()
        heard = (text or "").strip()
        self.stop_listening()
        if heard:
            self.handle_text(heard, spoken=True)
        else:
            self.speak("I did not catch that, sir. Could you repeat it?")

    def _on_stt_error(self, code, name):
        self._cancel_stt_timeout()
        self.stop_listening()
        # v3.0: a failed listen cancels any pending liveness challenge
        # — the owner can simply ask again.
        if self._challenge is not None:
            self._challenge = None
            self.speak("I could not hear your answer, sir — the check "
                       "is cancelled. Please ask me again.")
            return
        if code == 9:
            self.speak("I don't have the microphone permission, sir — "
                       "please allow it in the phone's Settings, under "
                       "Apps, J.A.R.V.I.S., Permissions, then try again.")
        elif code in (6, 7):
            self.speak("I could not hear you clearly, sir. "
                       "Please try again.")
        elif code == 8:
            self.speak("The microphone is busy, sir — please try again "
                       "in a moment.")
        else:
            self.speak("Speech recognition had a problem, sir (%s). "
                       "Please type your request instead." % name)

    def _on_stt_timeout(self, dt):
        if not self.listening:
            return
        self.stop_listening()
        # v3.0: silence cancels any pending liveness challenge.
        if self._challenge is not None:
            self._challenge = None
            self.speak("I did not hear your answer, sir — the check is "
                       "cancelled.")
            return
        self.speak("I did not hear anything, sir.")

    def _try_plyer_stt(self):
        """Fallback: the old plyer STT path (kept for devices where
        the native recognizer is unavailable)."""
        if not HAVE_PLYER or plyer_stt is None:
            self.listening = False
            self._release_wake_pause()
            self._speak_done(0)
            self.speak("Voice input is not available on this device, sir. "
                       "Please type your request instead.")
            return
        try:
            if not plyer_stt.exist():
                self.listening = False
                self._release_wake_pause()
                self._speak_done(0)
                self.speak("Speech recognition is not available on this "
                           "phone, sir. Please type your request instead.")
                return
        except Exception:
            pass
        try:
            plyer_stt.start()
        except Exception:
            self.listening = False
            self._release_wake_pause()
            self._speak_done(0)
            self.speak("I could not start the microphone, sir. "
                       "Please check the microphone permission and try again.")
            return
        self._stt_timer = Clock.schedule_interval(self._poll_stt, 0.3)

    def _poll_stt(self, dt):
        if not self.listening:
            return False
        results = []
        errors = []
        try:
            results = list(getattr(plyer_stt, "results", []) or [])
            errors = list(getattr(plyer_stt, "errors", []) or [])
        except Exception:
            pass
        if results:
            self.stop_listening()
            heard = results[0].strip()
            if heard:
                self.handle_text(heard, spoken=True)
            else:
                self.speak("I did not catch that, sir. Could you repeat it?")
            return False
        if errors:
            self.stop_listening()
            self.speak("I could not hear you clearly, sir. Please try again.")
            return False
        # give up after ~12 seconds of silence
        self._stt_elapsed = getattr(self, "_stt_elapsed", 0) + 0.3
        if self._stt_elapsed > 12:
            self.stop_listening()
            self.speak("I did not hear anything, sir.")
            return False
        return True

    def stop_listening(self):
        self.listening = False
        self._stt_elapsed = 0
        self._cancel_stt_timeout()
        if self._stt_timer is not None:
            try:
                self._stt_timer.cancel()
            except Exception:
                pass
            self._stt_timer = None
        try:
            if self._stt is not None:
                self._stt.stop()
        except Exception:
            pass
        try:
            if plyer_stt is not None and getattr(plyer_stt, "listening", False):
                plyer_stt.stop()
        except Exception:
            pass
        # Release the always-on listener service (it was paused while
        # the app listened for the command).
        self._release_wake_pause()
        self.reactor.energy = 0.35
        self.wave.level = 0.05

    # ------------------------------------------------------------ always-on
    # listener ("Jarvis" wake word) — v2.1

    def _listener_files(self):
        """(wake_path, pause_path, error_path) in the app files dir,
        shared with the listener service. None when not on Android."""
        if android_phone is None:
            return (None, None, None)
        try:
            d = android_phone.app_files_dir()
        except Exception:
            d = None
        if not d:
            return (None, None, None)
        return (os.path.join(d, "wake.txt"),
                os.path.join(d, "pause.txt"),
                os.path.join(d, "listener_error.txt"))

    def _check_wake_flag(self, dt):
        """Polled every second: did the listener service hear
        'Jarvis'? Also surfaces listener errors (e.g. no mic
        permission) once, as a chat line, not a repeated popup."""
        wake_path, pause_path, error_path = self._listener_files()
        if error_path:
            try:
                if os.path.exists(error_path):
                    with open(error_path, "r", encoding="utf-8") as f:
                        msg = f.read().strip()
                    os.remove(error_path)
                    if msg:
                        self.add_message("JARVIS", msg)
            except Exception:
                pass
        if not wake_path or self.listening:
            return
        try:
            if not os.path.exists(wake_path):
                return
            with open(wake_path, "r", encoding="utf-8") as f:
                ts = float((f.read().strip() or "0"))
            os.remove(wake_path)
        except Exception:
            return
        if time.time() - ts > 60:
            return  # stale wake — ignore
        # v3.0: a wake word from the always-on listener is not trusted
        # on its own — the voice lock checks that it really is the
        # owner speaking before Jarvis takes any order.
        self._verify_voice_then(self._greet_and_listen, "wake")

    def _greet_and_listen(self):
        """After a verified wake: pause the service, greet, then
        listen for the command. (Listening starts after the greeting
        is spoken, so the mic does not pick up Jarvis's own voice.)"""
        self._pause_listener_service()
        self.speak("Yes, sir?")
        secs = max(2.0, len("Yes, sir?") / 14.0)
        Clock.schedule_once(lambda dt: self._start_listening(), secs)

    def _pause_listener_service(self):
        """Tell the always-on service to stay off the mic while the
        app listens (manual tap or after a wake). Released by
        stop_listening() via _release_wake_pause()."""
        _, pause_path, _ = self._listener_files()
        if not pause_path:
            return
        try:
            with open(pause_path, "w", encoding="utf-8") as f:
                f.write("1")
            self._wake_pause_path = pause_path
        except Exception:
            pass

    def _release_wake_pause(self):
        if self._wake_pause_path:
            try:
                if os.path.exists(self._wake_pause_path):
                    os.remove(self._wake_pause_path)
            except Exception:
                pass
            self._wake_pause_path = None

    def _listener_service_class(self):
        """The generated service class, e.g.
        org.jarvis.jarvis.ServiceJarvislistener. Falls back to the
        base PythonService class if the generated one is not found."""
        try:
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            pkg = str(activity.getPackageName())
            try:
                return autoclass(pkg + ".ServiceJarvislistener")
            except Exception:
                return autoclass("org.kivy.android.PythonService")
        except Exception:
            return None

    def _start_listener_service(self):
        try:
            service = self._listener_service_class()
            if service is None:
                return False
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            service.start(activity, "ic_launcher", "Jarvis is listening",
                          "Say 'Jarvis' any time.", "")
            return True
        except Exception:
            return False

    def _stop_listener_service(self):
        try:
            service = self._listener_service_class()
            if service is None:
                return
            from jnius import autoclass
            activity = autoclass("org.kivy.android.PythonActivity").mActivity
            service.stop(activity)
        except Exception:
            pass

    def toggle_listener(self, *args):
        on = not self.config.get("listener_on", True)
        self.config["listener_on"] = on
        save_config(self.config)
        if self.listener_btn is not None:
            self.listener_btn.text = ("Listener: ON" if on
                                      else "Listener: OFF")
        if on:
            self._start_listener_service()
            self.speak("Always-on listening is on, sir — just say "
                       "'Jarvis' any time. Note that it uses more "
                       "battery while it listens.")
        else:
            self._stop_listener_service()
            self.speak("Always-on listening is off, sir. I will only "
                       "listen when you tap the microphone.")

    # ------------------------------------------------------------ voice lock
    # v3.0 — owner-only voice lock + liveness challenge + PIN backup.

    def _voice_lock_on(self):
        return self.voice_lock is not None and self.voice_lock.enrolled

    def _voice_session_valid(self):
        return self._voice_lock_on() and time.time() < self.voice_verified_until

    def _refresh_voicelock_label(self):
        try:
            if getattr(self, "voicelock_label", None) is not None \
                    and self.voice_lock is not None:
                self.voicelock_label.text = self.voice_lock.status_text()
        except Exception:
            pass

    def _verify_voice_then(self, on_ok, purpose="unlock"):
        """Gate an action behind the voice lock. Calls on_ok() once
        the owner is verified, or speaks a refusal.

        The check is once per session (5 minutes): Jarvis does not
        make the owner repeat "Hey Jarvis" before every single
        command. When the lock is off, or the session is still valid,
        on_ok() runs at once."""
        if not self._voice_lock_on() or self._voice_session_valid():
            try:
                on_ok()
            except Exception:
                pass
            return
        if not voice_lock.record_available():
            # No raw-audio capture on this device: fall back to the
            # random challenge over speech recognition.
            self._run_challenge(on_ok, purpose)
            return
        self.set_status("Voice check — say 'Hey Jarvis', sir.")
        self.speak("One moment, sir — say 'Hey Jarvis' so I know it is you.")
        # Give the greeting a moment to finish before opening the mic,
        # or Jarvis hears its own voice.

        def _done(pcm, err):
            Clock.schedule_once(
                lambda dt: self._on_voice_sample(pcm, err, on_ok), 0)

        Clock.schedule_once(
            lambda dt: voice_lock.record_async(2.5, _done), 2.2)

    def _on_voice_sample(self, pcm, err, on_ok):
        """Result of a voice-check recording (runs on the UI thread)."""
        if err or not pcm:
            self.speak("I could not hear your voice check, sir — "
                       "please try again, or use your backup PIN.")
            return
        try:
            ok, dist, diag = self.voice_lock.verify(pcm)
        except Exception:
            ok, dist, diag = False, 99.0, {}
        if ok:
            self.voice_fails = 0
            self.voice_verified_until = time.time() + VOICE_SESSION_SECS
            if isinstance(diag, dict) and diag.get("playback_flagged"):
                # Voice matches, but the audio looks like speaker
                # playback (best-effort heuristic) — accept the voice
                # but demand the random challenge before acting.
                self.speak("Your voice matches, sir — but that sounded "
                           "like it may have come from a speaker, so "
                           "please repeat a word for me.")
                self._run_challenge(on_ok, "playback check")
                return
            try:
                on_ok()
            except Exception:
                pass
            return
        self.voice_fails += 1
        self.add_message("JARVIS", "Voice check failed — that did not "
                         "match your enrolled voice.")
        if self.voice_fails >= VOICE_FAILS_BEFORE_PIN:
            self.speak("That does not sound like you, sir. Please enter "
                       "your backup PIN.")
            self.show_pin_popup(on_ok)
            return
        self.speak("I only answer to my owner, sir. That did not sound "
                   "like you.")

    def _run_challenge(self, on_ok, purpose="check"):
        """Random-word liveness challenge (the anti-recording gate).

        Jarvis speaks a RANDOM word/number and the user must repeat
        it. A fixed recording cannot answer a word it has never heard.
        The answer arrives through handle_text like any other speech.
        Used before sensitive actions when the voice session has
        expired, and when the playback heuristic fires."""
        if not HAVE_VOICE_LOCK or voice_lock is None:
            try:
                on_ok()
            except Exception:
                pass
            return
        word, answers = voice_lock.new_challenge()
        self._challenge = (word, answers, on_ok)
        self.speak("Before I do that, sir, please repeat this word: "
                   "%s." % word)
        secs = max(3.0, len(word) / 8.0 + 2.5)
        Clock.schedule_once(lambda dt: self._start_listening(), secs)

    def _sensitive_then(self, on_ok):
        """Gate a sensitive action (call, text, opening an app).

        Returns True when the caller may proceed right now; False
        when a challenge is running and on_ok will be called later,
        after the owner passes it. When the voice lock is off, or the
        voice session is still valid, there is no extra step."""
        if not self._voice_lock_on() or self._voice_session_valid():
            return True
        self._run_challenge(on_ok, "sensitive action")
        return False

    def _speak_after(self, reply):
        """Speak a reply produced by an async (challenge-gated) action."""
        if reply:
            self.speak(reply)

    def _gated_reply(self, fn):
        """Run a sensitive action now if no check is needed and return
        its reply; otherwise start the liveness challenge, run fn()
        after the owner passes it, and return a holding reply. fn()
        runs exactly once either way."""
        if self._sensitive_then(lambda: self._speak_after(fn())):
            return fn()
        return "One moment, sir — a quick voice check first."

    def _disable_voicelock(self):
        """Turn Voice Lock off (called after the PIN check passes)."""
        if self.voice_lock is not None:
            self.voice_lock.reset()
        self.voice_verified_until = 0.0
        self._refresh_voicelock_label()
        self.speak("Voice Lock is off, sir. Anyone can wake me now — "
                   "train your voice again any time from the "
                   "Train My Voice button.")

    # ------------------------------------------------------------ voice training
    # v3.0 — "Train my voice": 10 x "Hey Jarvis" recorded ON THE PHONE.

    def show_voice_training(self, *args, first_run=False):
        if self.voice_lock is None:
            text_popup("Train My Voice",
                       "Voice training needs your Android phone, sir — "
                       "it is not available on this device.")
            return
        title = ("Train My Voice — first run" if first_run
                 else "Train My Voice")
        body = (
            "Say 'Hey Jarvis' 10 times, one tap per sample. Your voice "
            "is stored ONLY on this phone — no audio is ever uploaded. "
            "After training, only your voice wakes Jarvis; anyone else "
            "hears 'I only answer to my owner'.\n\n"
            "Set a backup PIN too (4–8 digits): if your voice ever "
            "fails — a cold, a noisy room — the PIN opens Jarvis "
            "instead.\n\n"
            "Honest limit: a good recording of YOUR OWN voice saying "
            "'Hey Jarvis' can still pass the voice check. That is why "
            "Jarvis also asks you to repeat a random word before "
            "calls, texts and opening apps — a recording cannot answer "
            "a word it has never heard.")
        content = BoxLayout(orientation="vertical", spacing=10, padding=10)
        content.add_widget(Label(text=body, color=TEXT_COLOR, halign="left",
                                 valign="top", text_size=(None, None),
                                 size_hint_y=None, height=210))
        progress = Label(
            text="Samples: %d / %d" % (len(self.voice_lock.samples),
                                       voice_lock.ENROLL_COUNT),
            color=CYAN, size_hint_y=None, height=28, font_size=15)
        content.add_widget(progress)
        status = Label(text="Tap 'Record' and say 'Hey Jarvis'.",
                       color=MUTED_COLOR, size_hint_y=None, height=28)
        content.add_widget(status)
        pin_row = BoxLayout(size_hint_y=None, height=44, spacing=8)
        pin_input = TextInput(hint_text="Backup PIN (4–8 digits)",
                              multiline=False, password=True,
                              input_filter="int",
                              background_color=(0.08, 0.12, 0.2, 1),
                              foreground_color=TEXT_COLOR)
        pin_btn = Button(text="Save PIN", size_hint_x=None, width=100,
                         background_color=(0.1, 0.5, 0.65, 1))
        pin_row.add_widget(pin_input)
        pin_row.add_widget(pin_btn)
        content.add_widget(pin_row)
        btn_row = BoxLayout(size_hint_y=None, height=48, spacing=10)
        record_btn = Button(text="●  Record 'Hey Jarvis'",
                            background_color=(0.08, 0.45, 0.62, 1))
        retrain_btn = Button(text="Retrain", background_color=(0.4, 0.25, 0.1, 1))
        close_btn = Button(text="Close", background_color=(0.15, 0.2, 0.3, 1))
        btn_row.add_widget(record_btn)
        btn_row.add_widget(retrain_btn)
        btn_row.add_widget(close_btn)
        content.add_widget(btn_row)
        popup = Popup(title=title, content=content, size_hint=(0.94, 0.82),
                      background_color=(0.03, 0.05, 0.09, 1))
        close_btn.bind(on_release=popup.dismiss)

        def _save_pin(*a):
            ok, msg = self.voice_lock.set_pin(pin_input.text.strip())
            status.text = msg
            pin_input.text = ""

        def _record(*a):
            self._enroll_record(progress, status)

        def _retrain(*a):
            self.voice_lock.reset()
            progress.text = "Samples: 0 / %d" % voice_lock.ENROLL_COUNT
            status.text = "Old voice erased. Record 10 fresh samples."
            self._refresh_voicelock_label()

        pin_btn.bind(on_release=_save_pin)
        record_btn.bind(on_release=_record)
        retrain_btn.bind(on_release=_retrain)
        popup.open()

    def _enroll_record(self, progress_label, status_label):
        """Record one 'Hey Jarvis' training sample (worker thread for
        the audio, UI thread for the result)."""
        if self.voice_lock is None:
            return
        if len(self.voice_lock.samples) >= voice_lock.ENROLL_COUNT:
            status_label.text = "Already trained — tap Retrain to start over."
            return
        if not voice_lock.record_available():
            status_label.text = "Audio capture is not available on this device."
            return
        status_label.text = "Listening… say 'Hey Jarvis' now."

        def _done(pcm, err):
            def _ui(dt):
                if err or not pcm:
                    status_label.text = "I heard nothing clear: %s" % (
                        err or "please try again")
                    return
                ok, msg = self.voice_lock.enroll_sample(pcm)
                if not ok:
                    status_label.text = msg
                    return
                progress_label.text = "Samples: %d / %d" % (
                    len(self.voice_lock.samples), voice_lock.ENROLL_COUNT)
                if len(self.voice_lock.samples) >= voice_lock.ENROLL_COUNT:
                    ok2, msg2 = self.voice_lock.finish_enrollment()
                    status_label.text = msg2
                    self._refresh_voicelock_label()
                    self.speak(msg2)
                else:
                    status_label.text = msg + " Once more."
            Clock.schedule_once(_ui, 0)

        voice_lock.record_async(2.5, _done)

    def show_pin_popup(self, on_ok):
        """Backup-PIN entry (shown after repeated voice failures)."""
        content = BoxLayout(orientation="vertical", spacing=10, padding=10)
        content.add_widget(Label(
            text="Enter your backup PIN to unlock Jarvis.",
            color=TEXT_COLOR, size_hint_y=None, height=28))
        pin_input = TextInput(hint_text="PIN", multiline=False, password=True,
                              input_filter="int", size_hint_y=None, height=44,
                              background_color=(0.08, 0.12, 0.2, 1),
                              foreground_color=TEXT_COLOR)
        content.add_widget(pin_input)
        status = Label(text="", color=MUTED_COLOR, size_hint_y=None, height=28)
        content.add_widget(status)
        btn_row = BoxLayout(size_hint_y=None, height=48, spacing=10)
        ok_btn = Button(text="Unlock", background_color=(0.1, 0.5, 0.65, 1))
        cancel_btn = Button(text="Cancel", background_color=(0.15, 0.2, 0.3, 1))
        btn_row.add_widget(ok_btn)
        btn_row.add_widget(cancel_btn)
        content.add_widget(btn_row)
        popup = Popup(title="Backup PIN", content=content,
                      size_hint=(0.9, 0.5),
                      background_color=(0.03, 0.05, 0.09, 1))
        cancel_btn.bind(on_release=popup.dismiss)

        def _unlock(*a):
            if self.voice_lock is not None and self.voice_lock.check_pin(
                    pin_input.text.strip()):
                self.voice_fails = 0
                self.voice_verified_until = time.time() + VOICE_SESSION_SECS
                popup.dismiss()
                try:
                    on_ok()
                except Exception:
                    pass
            else:
                status.text = "Wrong PIN, sir. Please try again."

        ok_btn.bind(on_release=_unlock)
        popup.open()

    # ------------------------------------------------------------ input

    def on_send_text(self, *args):
        text = self.text_input.text.strip()
        if not text:
            return
        self.text_input.text = ""
        self.handle_text(text, spoken=False)

    def handle_text(self, text, spoken=False):
        self.add_message("YOU", text)
        # v3.0: a random-word challenge answer is checked first — the
        # challenge is Jarvis's anti-recording gate, so its answer
        # must never fall through to a command or to the AI brain.
        if self._challenge is not None:
            word, answers, on_ok = self._challenge
            self._challenge = None
            if voice_lock is not None and voice_lock.challenge_passed(
                    text, answers):
                self.voice_fails = 0
                self.voice_verified_until = time.time() + VOICE_SESSION_SECS
                try:
                    on_ok()
                except Exception:
                    pass
            else:
                self.speak("That was not the word, sir — I can't do "
                           "that without hearing it from you.")
            return
        # v3.0: an outstanding "say yes" question is answered next.
        if self._pending is not None:
            if self._answer_pending(text):
                return
        reply = self.run_command(text)
        if reply is None:
            # Not a built-in command: ask the AI brain.
            self.set_status("Thinking…")
            self.reactor.energy = 0.7
            threading.Thread(target=self._ask_brain_thread, args=(text,),
                             daemon=True).start()
        else:
            self.speak(reply)

    def _pick_from_list(self, text, matches):
        """Pick one contact from a same-name list, by number ('2',
        'second') or by name/number fragment. Returns the
        (display, number) tuple, or None when the text picks none."""
        t = (text or "").lower().strip()
        ordinals = {"first": 1, "second": 2, "third": 3, "fourth": 4,
                    "fifth": 5, "one": 1, "two": 2, "three": 3,
                    "four": 4, "five": 5}
        n = None
        m = re.search(r"\b(\d+)\b", t)
        if m:
            n = int(m.group(1))
        elif t in ordinals:
            n = ordinals[t]
        else:
            for word, num in ordinals.items():
                if word in t:
                    n = num
                    break
        if n is not None and 1 <= n <= len(matches):
            return matches[n - 1]
        for display, number in matches:
            if display.lower() in t or number.replace(" ", "") in t.replace(" ", ""):
                return (display, number)
        return None

    def _answer_pending(self, text):
        """Answer an outstanding confirmation. Returns True when the
        text was consumed as an answer (so it is not also run as a
        command). Pending kinds: 'call' (yes = dial), 'sms' (yes =
        send the composed text), 'pick_contact' (choose among
        same-name contacts), 'sms_text' (the dictated message body)."""
        t = (text or "").lower().strip()
        pending = self._pending
        yes = t in ("yes", "yeah", "yes please", "confirm", "ok", "okay",
                    "send it", "do it", "please do", "yep", "sure")
        no = t in ("no", "nope", "cancel", "don't", "dont", "stop",
                   "never mind", "nevermind")
        kind = pending.get("kind")
        if kind == "pick_contact":
            if no:
                self._pending = None
                self.speak("Cancelled, sir.")
                return True
            choice = self._pick_from_list(text, pending["matches"])
            if choice is None:
                return False  # not an answer — let it fall through
            self._pending = None
            display, number = choice
            if pending["action"] == "call":
                called_before = self.config.get("called_before", [])
                if display in called_before:
                    self.speak(self._do_call(display, number))
                else:
                    self._pending = {"kind": "call", "display": display,
                                     "number": number}
                    self.speak("Shall I call %s on %s, sir? Say yes "
                               "to call." % (display, number))
            else:  # sms — now compose in the chosen language
                self._compose_sms_async(display, number,
                                        pending.get("body") or "",
                                        pending.get("language") or "English")
            return True
        if kind == "sms_text":
            if no:
                self._pending = None
                self.speak("Cancelled, sir.")
                return True
            self._pending = None
            self._compose_sms_async(pending["display"], pending["number"],
                                    text.strip(),
                                    pending.get("language") or "English")
            return True
        if yes:
            self._pending = None
            if kind == "call":
                self.speak(self._do_call(pending["display"],
                                         pending["number"]))
            elif kind == "sms":
                self.speak(android_phone.text_number(
                    pending["display"], pending["number"], pending["text"]))
            return True
        if no:
            self._pending = None
            self.speak("Cancelled, sir.")
            return True
        return False

    def _ask_brain_thread(self, text):
        if not self.api_key:
            Clock.schedule_once(
                lambda dt: self.speak(
                    "My AI brain has no key yet, sir. Please add your Gemini "
                    "API key in Settings — it takes a minute, and it stays on "
                    "this phone only."), 0)
            Clock.schedule_once(lambda dt: self.show_settings(), 0.5)
            return
        reply, err = ask_gemini(text, self.api_key)
        if err == "key":
            Clock.schedule_once(
                lambda dt: self.speak(
                    "The Gemini key looks wrong or expired, sir. Please check "
                    "it in Settings."), 0)
            Clock.schedule_once(lambda dt: self.show_settings(), 0.5)
            return
        if err or not reply:
            Clock.schedule_once(
                lambda dt: self.speak(
                    "I could not reach my brain just now, sir. Please check "
                    "your internet connection and try again."), 0)
            return
        Clock.schedule_once(lambda dt: self.speak(reply), 0)

    # ------------------------------------------------------------ commands

    # ------------------------------------------------------------ calls &
    # texts — v3.0 exact-contact + confirmation + any-language SMS

    def _do_call(self, display, number):
        """Dial an already-resolved contact and remember it, so the
        next call to the same person needs no confirmation."""
        called = self.config.setdefault("called_before", [])
        if display not in called:
            called.append(display)
            save_config(self.config)
        return android_phone.call_number(display, number)

    def _start_call(self, name):
        """Start a call by name. Returns the reply to speak.

        EXACT-CONTACT RULE: exactly one match = that contact; several
        same-name matches = list them and ask which one (never guess);
        no match = say so. A first call to someone needs a spoken
        'yes' — the number is read back before dialling."""
        if android_phone is None:
            return "That needs your Android phone, sir."
        matches, problem = android_phone.resolve_contact_candidates(name)
        if problem:
            return problem
        if not matches:
            return ("I couldn't find anyone called %s in your contacts, "
                    "sir." % name)
        if len(matches) > 1:
            listed = "; ".join("%d. %s (%s)" % (i + 1, n, num)
                               for i, (n, num) in enumerate(matches[:5]))
            self._pending = {"kind": "pick_contact", "action": "call",
                             "matches": matches[:5], "name": name}
            return ("I found several people called %s, sir: %s. Which "
                    "one — say the number or the name?"
                    % (name, listed))
        display, number = matches[0]
        called_before = self.config.get("called_before", [])
        if display not in called_before:
            self._pending = {"kind": "call", "display": display,
                             "number": number}
            return ("Shall I call %s on %s, sir? Say yes to call."
                    % (display, number))
        return self._do_call(display, number)

    def _start_text(self, parsed):
        """Start a text message. `parsed` comes from
        parse_text_command: {"name", "language", "body"}.

        Same exact-contact rule as calls. The message is composed in
        the requested language (Gemini translates when needed), read
        back with recipient + language, and sent only on a spoken
        'yes' — Jarvis never sends a text the owner has not heard."""
        if android_phone is None:
            return "That needs your Android phone, sir."
        name = parsed["name"]
        language = parsed.get("language")
        body = parsed.get("body")
        matches, problem = android_phone.resolve_contact_candidates(name)
        if problem:
            return problem
        if not matches:
            return ("I couldn't find anyone called %s in your contacts, "
                    "sir." % name)
        if len(matches) > 1:
            listed = "; ".join("%d. %s (%s)" % (i + 1, n, num)
                               for i, (n, num) in enumerate(matches[:5]))
            self._pending = {"kind": "pick_contact", "action": "sms",
                             "matches": matches[:5], "name": name,
                             "body": body, "language": language}
            return ("I found several people called %s, sir: %s. Which "
                    "one — say the number or the name?"
                    % (name, listed))
        display, number = matches[0]
        if not body:
            self._pending = {"kind": "sms_text", "display": display,
                             "number": number, "language": language}
            lang_bit = (" in %s" % language) if language else ""
            return ("What should the text to %s%s say, sir?"
                    % (display, lang_bit))
        if not language and body:
            language = detect_message_language(body) or "English"
        self._compose_sms_async(display, number, body,
                                language or "English")
        return "One moment, sir — writing that text for you."

    def _compose_sms_async(self, display, number, body, language):
        """Translate/compose the SMS (worker thread), then read back
        the exact text + recipient + language and ask for a spoken
        'yes' before anything is sent."""
        def _work():
            final, err = body, None
            if language and language.lower() != "english":
                if not self.api_key:
                    Clock.schedule_once(
                        lambda dt: self.speak(
                            "I need your Gemini key in Settings to write "
                            "in %s, sir." % language), 0)
                    return
                final, err = translate_with_gemini(body, language,
                                                   self.api_key)
                if err or not final:
                    Clock.schedule_once(
                        lambda dt: self.speak(
                            "I could not write that in %s just now, sir. "
                            "Please check your internet connection."
                            % language), 0)
                    return

            def _ui(dt):
                self._pending = {"kind": "sms", "display": display,
                                 "number": number, "text": final,
                                 "language": language}
                self.speak("Here is the text for %s in %s, sir: %s. "
                           "Say yes to send it, or no to cancel."
                           % (display, language, final))

            Clock.schedule_once(_ui, 0)

        threading.Thread(target=_work, daemon=True).start()

    def run_command(self, text):
        """Built-in phone tasks. Returns a reply string, or None to use AI."""
        t = text.lower().strip()

        if "open youtube studio" in t or "youtube studio" in t:
            open_url("https://studio.youtube.com")
            return "Opening YouTube Studio, sir."
        if "open youtube" in t:
            open_url("https://www.youtube.com")
            return "Opening YouTube, sir."
        # v3.0 — Google Lens. Must come before "open google" below:
        # "open google lens" contains "open google", and without this
        # check it would just open google.com.
        if "google lens" in t or t in ("lens", "open lens"):
            if android_phone is None:
                return "That needs your Android phone, sir."
            return self._gated_reply(android_phone.open_google_lens)
        if "open google" in t:
            open_url("https://www.google.com")
            return "Opening Google, sir."

        if "what time" in t or t in ("time", "time please"):
            return "It is " + datetime.now().strftime("%I:%M %p") + ", sir."
        if "date" in t:
            return "Today is " + datetime.now().strftime("%A, %d %B %Y") + ", sir."

        if "weather" in t:
            w = get_weather()
            if w:
                return w
            return ("I could not fetch the weather just now, sir. "
                    "Please check your internet connection.")

        # v3.0 — Circle to Search, honestly. Jarvis cannot circle
        # anything on the screen itself (see CIRCLE_TO_SEARCH_TEXT).
        # "search for the red car on my screen" searches by name
        # instead, as an image search. This must come BEFORE the
        # generic "search ..." branch below, or it would never run.
        if "circle to search" in t:
            return CIRCLE_TO_SEARCH_TEXT
        if "what's on my screen" in t or "what is on my screen" in t \
                or "search my screen" in t:
            return ("Tell me what you see, sir — for example, 'search "
                    "for the red car on my screen' — and I will search "
                    "for it. Or say 'open Google Lens' to point the "
                    "camera at it. I can't circle things on the screen "
                    "myself: Circle to Search needs your finger — "
                    "long-press the home bar and circle it.")
        screen_q = parse_screen_search(text)
        if screen_q:
            open_url("https://www.google.com/search?tbm=isch&q="
                     + screen_q.replace(" ", "+"))
            return ("Searching for images of %s, sir. If it is something "
                    "in front of you, say 'open Google Lens' and point "
                    "the camera at it." % screen_q)

        if t.startswith("search"):
            q = re.sub(r"^search( for| the web for)?", "", t).strip()
            if not q:
                return "What shall I search for, sir?"
            open_url("https://www.google.com/search?q=" + q.replace(" ", "+"))
            return "Searching the web for " + q + ", sir."

        if t.startswith("note ") or t.startswith("take a note"):
            note = re.sub(r"^(note|take a note)\s*", "", t, count=1).strip()
            if not note:
                return "What should I note down, sir?"
            try:
                os.makedirs(data_dir(), exist_ok=True)
                with open(notes_path(), "a", encoding="utf-8") as f:
                    f.write(datetime.now().strftime("%Y-%m-%d %H:%M") + " — "
                            + text.strip()[text.lower().find("note") + 4:].strip()
                            + "\n")
                return "Noted, sir."
            except Exception:
                return "I could not save that note, sir."

        if "show notes" in t or "read notes" in t or "my notes" in t:
            self.show_notes()
            return "Here are your notes, sir."

        m = re.search(r"timer (\d+)\s*(minute|minutes|second|seconds)", t)
        if m:
            amount = int(m.group(1))
            unit = m.group(2)
            secs = amount * 60 if "minute" in unit else amount
            unit_word = ("minute" if amount == 1 else "minutes") if "minute" in unit \
                else ("second" if amount == 1 else "seconds")
            label = "%d %s" % (amount, unit_word)
            info = {"label": label, "fires_at": time.time() + secs}

            def _fire(dt, _info=info):
                try:
                    self._timer_info.remove(_info)
                except ValueError:
                    pass
                self.speak("Your timer is finished, sir.")

            ev = Clock.schedule_once(_fire, secs)
            info["event"] = ev
            self._timers.append(ev)
            self._timer_info.append(info)
            return "Timer set for %s, sir." % label

        if t in ("hello", "hi", "hey jarvis", "jarvis"):
            return "At your service, sir. How may I help?"
        if "thank" in t:
            return "Always a pleasure, sir."

        # ---- voice-lock settings (v3.0) — by voice or by typing
        if t in ("train my voice", "train voice", "set up voice lock",
                 "voice training"):
            self.show_voice_training()
            return "Opening voice training, sir — tap Record and say " \
                   "'Hey Jarvis' ten times."
        if t.startswith("voice lock "):
            level = t.replace("voice lock", "", 1).strip()
            if level in ("strict", "balanced", "relaxed") \
                    and self.voice_lock is not None:
                self.voice_lock.threshold_name = level
                if self.voice_lock.enrolled:
                    self.voice_lock.save()
                self._refresh_voicelock_label()
                return "Voice check set to %s, sir." % level
            return ("Say 'voice lock strict', 'balanced' or 'relaxed', "
                    "sir.")
        if t in ("turn voice lock off", "disable voice lock",
                 "voice lock off"):
            if not self._voice_lock_on():
                return "Voice Lock is already off, sir."
            self.show_pin_popup(self._disable_voicelock)
            return ("Please enter your backup PIN to turn Voice Lock "
                    "off, sir.")

        # ---- phone powers (android_phone.py; degrade gracefully off-Android)
        if android_phone is not None:
            if ("open phone" in t or "unlock phone" in t
                    or "unlock my phone" in t):
                return android_phone.unlock_phone()
            if t in ("call", "phone"):
                return "Who should I call, sir?"
            if t in ("text", "message", "send sms", "send a text",
                     "send a sms"):
                return ("Who should I text, and what should it say, sir? "
                        "For example, 'Text Mum I'll be late'.")

            # Calls — v3.0 exact-contact rule + confirmation for a
            # first call (see _start_call). Gated by the liveness
            # challenge when the voice session has expired.
            m = re.match(r"(?i)^(?:call|phone)\s+(.+?)\s*$", text.strip())
            if m:
                name = m.group(1).strip()
                return self._gated_reply(lambda: self._start_call(name))

            # Texts — v3.0: any language, read back, spoken "yes"
            # before sending (see _start_text). Also gated.
            m = re.match(
                r"(?i)^send\s+(?:an?\s+)?(?:sms|text|message)\s+to\s+([^\s,]+)"
                r"(?:\s+(.+))?$", text.strip())
            if m:
                parsed = {"name": m.group(1),
                          "language": None,
                          "body": (m.group(2) or "").strip() or None}
                return self._gated_reply(lambda: self._start_text(parsed))
            parsed = parse_text_command(text)
            if parsed is not None:
                return self._gated_reply(lambda: self._start_text(parsed))

            # WhatsApp — OPTIONAL, pre-fill only (v3.0): opens the
            # WhatsApp chat with the message typed; the user taps
            # send in WhatsApp. Android lets no app send it directly.
            m = re.match(r"(?i)^whatsapp\s+([^\s,]+)(?:\s+(.+))?$",
                         text.strip())
            if m:
                wa_name = m.group(1)
                wa_body = (m.group(2) or "").strip()
                if not wa_body:
                    return ("What should the WhatsApp message to %s say, "
                            "sir?" % wa_name)
                return self._gated_reply(
                    lambda: android_phone.open_whatsapp(wa_name, wa_body))

            m = re.search(
                r"(?i)set\s+(?:an\s+)?alarm\s+(?:for\s+)?(\d{1,2})"
                r"(?::(\d{2}))?\s*(am|pm)?", text)
            if m:
                hour = int(m.group(1))
                minute = int(m.group(2)) if m.group(2) else 0
                ampm = (m.group(3) or "").lower()
                if ampm == "pm" and hour < 12:
                    hour += 12
                elif ampm == "am" and hour == 12:
                    hour = 0
                if hour > 23 or minute > 59:
                    return ("That time doesn't look right, sir — try "
                            "'set alarm for 7 am' or 'set alarm for 19:30'.")
                return android_phone.set_alarm(hour, minute)
            if "set alarm" in t or "set an alarm" in t:
                return ("What time should I set the alarm for, sir? "
                        "For example, 'set alarm for 7 am'.")

            if "flashlight" in t or "torch" in t:
                if "off" in t:
                    return android_phone.set_flashlight(False)
                if "on" in t:
                    return android_phone.set_flashlight(True)
                return "Flashlight on or off, sir?"

            if "battery" in t or "system status" in t:
                return android_phone.battery_status()

            if t.startswith("good morning") or t in ("briefing",
                                                     "morning briefing"):
                return self.morning_briefing()

            m = re.match(r"(?i)^(?:open|launch)\s+(.+?)\s*$", text.strip())
            if m:
                app_name = m.group(1).strip()
                return self._gated_reply(
                    lambda: android_phone.open_app(app_name))

        return None

    def morning_briefing(self):
        """One spoken summary: time, date, weather, today's notes,
        running timers."""
        now = datetime.now()
        parts = ["Good morning, sir. It is " + now.strftime("%I:%M %p")
                 + " on " + now.strftime("%A, %d %B") + "."]
        w = get_weather()
        parts.append(w if w else "I could not fetch the weather just now.")
        today = now.strftime("%Y-%m-%d")
        todays = []
        try:
            with open(notes_path(), "r", encoding="utf-8") as f:
                for line in f:
                    if line.startswith(today):
                        todays.append(line.strip().split("—", 1)[-1].strip())
        except Exception:
            pass
        if todays:
            parts.append("Your notes for today: " + "; ".join(todays) + ".")
        else:
            parts.append("No notes for today.")
        pending = [i for i in getattr(self, "_timer_info", [])
                   if i["fires_at"] > time.time()]
        if pending:
            parts.append("You have %d timer%s still running."
                         % (len(pending), "s" if len(pending) != 1 else ""))
        else:
            parts.append("No timers running.")
        return " ".join(parts)

    # ------------------------------------------------------------ popups

    def show_commands(self, *args):
        text_popup("Commands", COMMANDS_TEXT)

    def show_notes(self, *args):
        try:
            with open(notes_path(), "r", encoding="utf-8") as f:
                saved = f.read().strip()
        except Exception:
            saved = ""
        body = "Your notes:\n\n" + (saved if saved else "(No notes yet.)")
        content = BoxLayout(orientation="vertical", spacing=10, padding=10)
        content.add_widget(Label(text=body, color=TEXT_COLOR, halign="left",
                                 valign="top", size_hint_y=1))
        ti = TextInput(hint_text="Add a note…", multiline=False, size_hint_y=None,
                       height=44, background_color=(0.08, 0.12, 0.2, 1),
                       foreground_color=TEXT_COLOR)
        content.add_widget(ti)
        btns = BoxLayout(size_hint_y=None, height=48, spacing=10)
        close_btn = Button(text="Close", background_color=(0.15, 0.2, 0.3, 1))
        save_btn = Button(text="Save note", background_color=(0.1, 0.5, 0.65, 1))
        btns.add_widget(close_btn)
        btns.add_widget(save_btn)
        popup = Popup(title="Notes", content=content, size_hint=(0.92, 0.7),
                      background_color=(0.03, 0.05, 0.09, 1))
        close_btn.bind(on_release=popup.dismiss)

        def _save(*a):
            note = ti.text.strip()
            if note:
                try:
                    os.makedirs(data_dir(), exist_ok=True)
                    with open(notes_path(), "a", encoding="utf-8") as f:
                        f.write(datetime.now().strftime("%Y-%m-%d %H:%M")
                                + " — " + note + "\n")
                except Exception:
                    pass
            popup.dismiss()
            self.show_notes()

        save_btn.bind(on_release=_save)
        content.add_widget(btns)
        popup.open()

    def show_settings(self, *args, first_run=False):
        body = (
            "Gemini API key (entered once, stored only on this phone):\n"
            "Get a free key at Google AI Studio — aistudio.google.com — "
            "then paste it here.\n"
            "Without a key I can still open apps, tell the time and weather, "
            "take notes and set timers, but I cannot answer questions."
            if first_run else
            "Gemini API key (stored only on this phone):"
        )
        # v2.1: show which voice is actually in use, so a wrong (female)
        # voice can be spotted at a glance.
        try:
            if HAVE_ANDROID_TTS and android_tts is not None:
                body += "\n\n" + android_tts.describe_voice() + "."
        except Exception:
            pass
        # v3.0: Voice Lock status + permissions, so the owner can see
        # exactly what is trained, how strict the check is, and which
        # permissions are still denied — without guessing.
        try:
            if self.voice_lock is not None:
                body += "\n\n" + self.voice_lock.status_text() + "."
                body += ("\nSay 'voice lock strict / balanced / relaxed' "
                         "to change how strict the voice check is, "
                         "'train my voice' to re-train, or 'turn voice "
                         "lock off' (needs your PIN) to disable it.")
        except Exception:
            pass
        try:
            if android_phone is not None:
                body += ("\n\nPermissions:\n"
                         + android_phone.describe_permissions())
        except Exception:
            pass

        def _save(value):
            if value:
                self.api_key = value
                self.config["gemini_key"] = value
                save_config(self.config)
                self.speak("Thank you, sir. My brain is online now.")

        text_popup("Settings", body, input_hint="Paste Gemini API key here",
                   on_save=_save, save_label="Save key")


if __name__ == "__main__":
    JarvisApp().run()
