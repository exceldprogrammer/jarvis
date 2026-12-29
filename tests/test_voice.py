"""Speech in, speech out, with sound files standing in for the microphone and speaker."""
import numpy as np, pytest
from jarvis import voice as V, config
from jarvis.hub import Hub
from jarvis.__main__ import voice_loop, ScreenUI
if not V.WHISPER.exists(): pytest.skip("speech files not installed", allow_module_level=True)

class Done(Exception): pass
class Mic:
    a = np.zeros(0, np.float32)
    def read(self):
        if len(self.a) < V.BLOCK: raise Done
        b, self.a = self.a[:V.BLOCK], self.a[V.BLOCK:]; return b
    def clear(self): pass
class Speaker:
    n = 0
    def play(self, s, r, stopped): self.n += len(s)

@pytest.fixture(scope="module")
def voice():
    config.HOME.mkdir(exist_ok=True); return V.Voice(config.Config(), Mic(), Speaker(), Hub())
@pytest.fixture
def v(voice): voice.hub = Hub(); return voice

def speech(v, text, gain=1):
    ch = list(v.tts.synthesize(text, v.tts_config)); x = np.concatenate([c.audio_float_array for c in ch]); r = ch[0].sample_rate
    n = int(len(x) * V.RATE / r); return gain * np.interp(np.linspace(0, len(x) - 1, n), np.arange(len(x)), x).astype(np.float32)
quiet = lambda s: np.random.default_rng(0).normal(0, .0003, int(s * V.RATE)).astype(np.float32)

def run(v, j, llm, sound, script):
    v.mic.a = np.concatenate(sound); llm.script = script; said = []
    j.ui = ScreenUI(v, v.hub); say = j.ui.say; j.ui.say = lambda t: (said.append(t), say(t)); j.start = lambda: None
    return said

@pytest.mark.parametrize("gain", [1, .04])
def test_whole_conversation(v, j, llm, gain):
    s = lambda t: speech(v, t, gain)
    # ignored talk, one-breath request, a follow-up, silence, wake + pause + request, goodbye
    said = run(v, j, llm, (quiet(1), s("The weather was lovely yesterday."), quiet(1), s("Hi Jarvis, how are you today?"), quiet(2),
        s("Tell me a joke please."), quiet(9), s("Hey Jarvis."), quiet(2.5), s("What should I eat tonight?"), quiet(2), s("Goodbye Jarvis."), quiet(2)),
        ["Very well.", "No.", "Soup."])
    voice_loop(j, v, v.hub)
    asked = [r["messages"][-1]["content"].lower() for r in llm.requests]
    assert "how are you" in asked[0] and "jarvis" not in asked[0] and "joke" in asked[1] and "eat tonight" in asked[2] and len(asked) == 3
    assert said[1:4] == ["Very well.", "No.", "Yes?"] and said[-1].startswith("Goodbye") and "hearing" in v.hub.times and "first words" in v.hub.times

def test_click_type_and_stop(v, j, llm):
    said = run(v, j, llm, (quiet(1), speech(v, "Tell me a story."), quiet(30)), ["Once.", "Hello."])
    v.hub.talk = True
    with pytest.raises(Done): voice_loop(j, v, v.hub)
    assert "story" in llm.requests[0]["messages"][-1]["content"]
    v.mic.a = quiet(30); v.hub.typed.append("hello there")
    with pytest.raises(Done): voice_loop(j, v, v.hub)
    assert "hello there" in llm.requests[1]["messages"][-1]["content"]
    n = v.speaker.n; v.hub.stop(); v.say("This is not spoken."); assert v.speaker.n == n

@pytest.mark.parametrize("answer,ok", [("Yes, go ahead.", True), ("No, don't do that.", False), ("Bananas are yellow.", False)])
def test_confirm(v, answer, ok):
    v.mic.a = np.concatenate([quiet(.5), speech(v, answer), quiet(2)] * 2 + [quiet(9)]); assert v.confirm("May I?", .3) is ok

def test_confirm_by_click(v):
    v.mic.a = quiet(9); say = v.say
    def click(t): say(t); v.hub.decision = True
    v.say = click; assert v.confirm("May I?"); del v.say

def test_speaks_first_then_hears_the_answer(v, j, llm):
    said = run(v, j, llm, (quiet(3), speech(v, "Thank you, what should I do?"), quiet(9), speech(v, "Hey Jarvis."), quiet(2.5), speech(v, "Goodbye."), quiet(2)), ["Plug me in."])
    j.start = lambda: j.watcher.tell("The battery is at 9 percent.", urgent=True)
    voice_loop(j, v, v.hub)
    assert said[1:] == ["The battery is at 9 percent.", "Plug me in.", "Yes?", "Goodbye. I'll be here when you need me."]

def test_slow_answers_get_a_word(v, j, llm):
    ui = ScreenUI(v, v.hub); n = v.speaker.n; ui.hearing_from_you("x"); ui.still_thinking(); assert v.speaker.n > n; ui.answered(); n = v.speaker.n; ui.still_thinking(); assert v.speaker.n == n

def test_female_voices(v):
    if len(V.installed_voices()) < 3: pytest.skip("not installed")
    for name in ("jenny", "hannah", "alan"):
        v.cfg.voice = name; v.load_voice(); assert V.VOICES[name][2].split("-")[1] in str(V.VOICES[name]) and len(speech(v, "Hello.")) > 3000

@pytest.mark.parametrize("heard,left", [("Hi Jarvis, what time is it?", "what time is it?"), ("Hi, Jardis. What's up?", "What's up?"), ("Hijaraphus, open it", "open it"),
    ("Hey Travis", ""), ("Jarvis stop", "stop"), ("I drive to school", "I drive to school"), ("Hello, how are you?", "Hello, how are you?"), ("", ""), ("Harvest is over", "Harvest is over")])
def test_strip_wake(heard, left): assert V.strip_wake(heard) == left
