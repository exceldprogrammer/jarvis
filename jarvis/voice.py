"""Ears and mouth. Wake word, speech recognition and speech all run on this computer."""
import difflib
import queue
import re
import threading
import time

import numpy as np

from .config import HOME

RATE = 16000
BLOCK = 1600  # 0.1 seconds
MODELS = HOME / "models"
KWS = MODELS / "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
WHISPER = MODELS / "sherpa-onnx-whisper-base.en"
VAD = MODELS / "silero_vad.onnx"
VOICES = {  # name: (what the user sees, folder, file)
    "alan": ("Alan, British man", "vits-piper-en_GB-alan-medium", "en_GB-alan-medium.onnx"),
    "jenny": ("Jenny, British woman", "vits-piper-en_GB-jenny_dioco-medium", "en_GB-jenny_dioco-medium.onnx"),
    "hannah": ("Hannah, American woman", "vits-piper-en_US-hfc_female-medium", "en_US-hfc_female-medium.onnx"),
}
WAKE_LEVEL = {"low": 0.5, "normal": 0.3, "high": 0.15}

# Only for the backup wake word detector: each phrase, split into the word pieces it knows.
WAKE_PHRASES = {"HI JARVIS": "▁HI ▁JA R VI S", "HEY JARVIS": "▁HE Y ▁JA R VI S", "HELLO JARVIS": "▁HE LL O ▁JA R VI S"}
GREETING = {"hi", "hey", "hello", "high", "he", "i", "ok", "okay", "oh"}
YES = re.compile(r"\b(yes|yeah|yep|yup|sure|okay|ok|go ahead|do it|please do|of course)\b", re.I)
NO = re.compile(r"\b(no|nope|don't|dont|do not|not|stop|cancel|never|wait)\b", re.I)


def microphones() -> list[str]:
    import sounddevice as sd
    host = sd.query_hostapis(sd.default.hostapi)
    return [sd.query_devices(i)["name"] for i in host["devices"] if sd.query_devices(i)["max_input_channels"] > 0]


class Microphone:
    def __init__(self, cfg, hub):
        self.cfg, self.hub, self.q = cfg, hub, queue.Queue()
        self.stream = None
        self._open()

    def _open(self):
        import sounddevice as sd
        device = None
        if self.cfg.microphone:
            host = sd.query_hostapis(sd.default.hostapi)
            device = next((i for i in host["devices"] if self.cfg.microphone in sd.query_devices(i)["name"]
                           and sd.query_devices(i)["max_input_channels"] > 0), None)
        self.stream = sd.InputStream(samplerate=RATE, channels=1, dtype="float32", blocksize=BLOCK, device=device, callback=self._heard)
        self.stream.start()

    def _heard(self, data, *_):
        block = np.zeros(len(data), np.float32) if self.hub.muted else data[:, 0].copy()
        self.hub.set_level(float(np.sqrt((block ** 2).mean())))
        self.q.put(block)

    def read(self) -> np.ndarray:
        while True:
            try:
                return self.q.get(timeout=5)
            except queue.Empty:  # the PC slept, or the microphone was unplugged: connect again
                self.reopen()

    def reopen(self):
        import sounddevice as sd
        try:
            if self.stream:
                self.stream.close()
            sd._terminate()
            sd._initialize()
            self._open()
        except Exception as e:
            self.hub.problem(f"Microphone: {e}")
            time.sleep(2)

    def clear(self) -> None:
        with self.q.mutex:
            self.q.queue.clear()


class NoMicrophone:
    """Keeps Jarvis usable by typing when there is no microphone."""
    def read(self):
        time.sleep(BLOCK / RATE)
        return np.zeros(BLOCK, np.float32)

    def reopen(self): pass
    def clear(self): pass


class Speaker:
    def play(self, samples: np.ndarray, rate: int, stopped) -> None:
        import sounddevice as sd
        sd.play(samples, rate)
        end = time.time() + len(samples) / rate + 0.1
        while time.time() < end:
            if stopped():
                sd.stop()
                return
            time.sleep(0.03)


class WakeWord:
    """Listens for "Hi Jarvis" with openWakeWord, or with a weaker backup where that can't run."""
    def __init__(self, so):
        try:
            from pyopen_wakeword import Model, OpenWakeWord, OpenWakeWordFeatures
            self.make = lambda: (OpenWakeWordFeatures.from_builtin(), OpenWakeWord.from_builtin(Model.HEY_JARVIS))
            self.make()
            self.backup = None
        except Exception:
            phrases = HOME / "wake_phrases.txt"
            phrases.write_text("".join(f"{v} @{k.replace(' ', '_')}\n" for k, v in WAKE_PHRASES.items()), "utf-8", newline="\n")
            part = lambda name: str(KWS / f"{name}-epoch-12-avg-2-chunk-16-left-64.onnx")
            self.backup = so.KeywordSpotter(
                tokens=str(KWS / "tokens.txt"), encoder=part("encoder"), decoder=part("decoder"), joiner=part("joiner"),
                keywords_file=str(phrases), keywords_score=2.0, keywords_threshold=0.1, num_threads=1)

    def start(self):
        if self.backup:
            self.stream = self.backup.create_stream()
        else:
            self.features, self.model = self.make()

    def hears(self, block: np.ndarray, level: float) -> bool:
        if self.backup:
            self.stream.accept_waveform(RATE, block)
            while self.backup.is_ready(self.stream):
                self.backup.decode_stream(self.stream)
                if self.backup.get_result(self.stream):
                    return True
            return False
        pcm = (np.clip(block, -1, 1) * 32767).astype(np.int16).tobytes()
        scores = [p for f in self.features.process_streaming(pcm) for p in self.model.process_streaming(f)]
        return max(scores, default=0) >= level


class Voice:
    def __init__(self, cfg, mic, speaker, hub):
        import sherpa_onnx
        for p in (WHISPER, VAD):
            if not p.exists():
                raise FileNotFoundError(f"{p.name} is missing. Run setup again.")
        self.cfg, self.mic, self.speaker, self.so, self.hub = cfg, mic, speaker, sherpa_onnx, hub
        self.wake = WakeWord(sherpa_onnx)
        self.asr = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=str(WHISPER / "base.en-encoder.int8.onnx"), decoder=str(WHISPER / "base.en-decoder.int8.onnx"),
            tokens=str(WHISPER / "base.en-tokens.txt"), language="en", num_threads=4)
        self.lock = threading.Lock()  # one voice at a time
        self.load_voice()

    def load_voice(self) -> None:
        try:
            from piper_tts import PiperVoice, SynthesisConfig
        except ImportError:
            from piper import PiperVoice, SynthesisConfig
        have = installed_voices()
        if not have:
            raise FileNotFoundError("The voice files are missing. Run setup again.")
        name = self.cfg.voice if self.cfg.voice in have else next(iter(have))
        _, folder, file = VOICES[name]
        tts = PiperVoice.load(str(MODELS / folder / file))
        with self.lock:
            self.tts, self.tts_config = tts, SynthesisConfig(length_scale=1 / self.cfg.voice_speed)

    def say(self, text: str) -> None:
        text = re.sub(r"[*_`#]+", "", text).strip()
        if not text or self.hub.stopped:
            return
        with self.lock:
            for chunk in self.tts.synthesize(text, self.tts_config):
                if self.hub.stopped:
                    break
                audio, rate = chunk.audio_float_array, chunk.sample_rate
                step = rate // 20
                self.hub.speaking([round(float(np.sqrt((audio[i:i + step] ** 2).mean())), 3) for i in range(0, len(audio), step)])
                self.speaker.play(audio, rate, lambda: self.hub.stopped)
        self.mic.clear()  # don't listen to ourselves

    def wait(self, idle) -> tuple[str, object]:
        """Wait for something to do: ("wake", last second of audio), ("text", words typed), ("talk", None) when
        the user clicks the sphere, or ("spoke", None) after idle(), called about once a second, returned True."""
        self.wake.start()
        recent, n = [], 0
        while True:
            block = self.mic.read()
            recent = (recent + [block])[-10:]
            self.gain(block)  # keep track of how loud this microphone is
            if self.hub.typed:
                return "text", self.hub.typed.popleft()
            if self.hub.take_talk():
                self.mic.clear()
                return "talk", None
            if self.wake.hears(block, WAKE_LEVEL.get(self.cfg.wake_sensitivity, 0.3)):
                return "wake", np.concatenate(recent)
            n += 1
            if n % 10 == 0 and idle():
                return "spoke", None

    def listen(self, wait: float, before: np.ndarray | None = None, limit: float = 30, give_up=lambda: False) -> str:
        """Record until the speaker pauses, then return the words. Empty if nobody speaks within `wait` seconds.
        `before` is the audio with "Hi Jarvis" in it, used when the request follows without a pause."""
        c = self.so.VadModelConfig()
        c.silero_vad.model = str(VAD)
        c.silero_vad.threshold = 0.4
        c.silero_vad.min_silence_duration = 0.1
        c.sample_rate = RATE
        vad = self.so.VoiceActivityDetector(c, buffer_size_in_seconds=60)
        audio, speech, quiet, total, first = [], 0.0, 0.0, 0.0, None
        while total < limit:
            block = self.mic.read()
            if self.hub.typed:
                return self.hub.typed.popleft()
            if give_up():
                return ""
            total += len(block) / RATE
            vad.accept_waveform(block * self.gain(block))
            audio.append(block)
            if vad.is_speech_detected():
                if first is None:
                    first = total
                speech, quiet = speech + len(block) / RATE, 0.0
            else:
                quiet += len(block) / RATE
                if speech and quiet >= self.cfg.end_of_speech_seconds:
                    if speech >= 0.25 and not (before is not None and first <= 0.2 and speech <= 0.3):
                        break
                    speech, first = 0.0, None  # a click, or just the end of the word "Jarvis"
                if not speech:
                    if total >= wait:
                        return ""
                    audio = audio[-5:]
        joined = before is not None and first is not None and first <= 0.6
        started = time.time()
        self.hub.set(state="thinking")
        text = self.transcribe(np.concatenate(([before] if joined else []) + audio))
        self.hub.timing("hearing", time.time() - started)
        return strip_wake(text) if before is not None else text

    def gain(self, block) -> float:
        """Lift a quiet microphone. Follows the loudest recent sound, slowly falling."""
        self.peak = max(float(np.abs(block).max()), getattr(self, "peak", 0.05) * 0.98, 0.01)
        return max(1.0, 0.3 / self.peak)

    def transcribe(self, samples: np.ndarray) -> str:
        s = self.asr.create_stream()
        s.accept_waveform(RATE, np.concatenate([samples, np.zeros(RATE // 2, np.float32)]))
        self.asr.decode_stream(s)
        # On very short sounds the recogniser can get stuck repeating itself.
        text = re.sub(r"\b(.{2,60}?)(?:\W+\1\b){2,}", r"\1", s.result.text.strip(), flags=re.I)
        return "" if re.fullmatch(r"[\[(].*[\])]|\W*", text) else text  # "[MUSIC]" and similar

    def confirm(self, question: str, seconds: float = 20) -> bool:
        """Only a clear yes counts, spoken or clicked. Silence is a no."""
        self.hub.decision = None
        self.say(question + " Yes or no?")
        until = time.time() + seconds
        while time.time() < until and self.hub.decision is None:
            self.hub.set(state="asking")
            heard = self.listen(3, limit=8, give_up=lambda: self.hub.decision is not None)
            if NO.search(heard):
                return False
            if YES.search(heard):
                return True
            if heard:
                self.say("Sorry, was that a yes or a no?")
        if self.hub.decision is None:
            self.say("I'll take that as a no.")
        return bool(self.hub.decision)


def installed_voices() -> dict[str, str]:
    return {k: label for k, (label, folder, file) in VOICES.items() if (MODELS / folder / file).exists()}


def strip_wake(text: str) -> str:
    """Remove "Hi Jarvis" from the start, also when it was misheard as something like "Hi, Jardis"."""
    words = text.split()
    plain = [re.sub(r"\W", "", w).lower() for w in words]
    alike = lambda w, target="jarvis": difflib.SequenceMatcher(None, w, target).ratio()
    if plain and (alike(plain[0]) >= 0.65 or (plain[0].startswith(("hi", "hy", "hey")) and alike(plain[0], "hijarvis") >= 0.5)):
        words = words[1:]
    elif len(plain) > 1 and plain[0] in GREETING and alike(plain[1]) >= 0.5:
        words = words[2:]
    return " ".join(words).strip(" ,.!?") and " ".join(words).lstrip(" ,.!?")
