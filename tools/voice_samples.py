"""Render the same guidance line in each shortlisted voice to voice-samples/*.wav,
plus one combined file that says each voice's name before its sample."""
import sys, pathlib; sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))  # run from anywhere
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro_onnx import Kokoro

HERE = Path(__file__).resolve().parent.parent
OUT = HERE / "voice-samples"
OUT.mkdir(exist_ok=True)
k = Kokoro(str(HERE / "models/kokoro-v1.0.onnx"), str(HERE / "models/voices-v1.0.bin"))

LINE = ("Nice, you're in Display settings now. Scroll down a little to Scale, "
        "and pick a hundred and twenty-five percent from the drop-down. That should make everything easier to read.")

VOICES = {  # name: (accent, description)
    "af_heart": ("US", "warm female, the default"),
    "af_bella": ("US", "bright, expressive female"),
    "af_nicole": ("US", "soft, calm female, close-mic"),
    "af_sarah": ("US", "clear, neutral female"),
    "af_kore": ("US", "relaxed female"),
    "am_michael": ("US", "warm, steady male"),
    "am_fenrir": ("US", "deeper male"),
    "am_puck": ("US", "lively male"),
    "am_echo": ("US", "plain male"),
    "bf_emma": ("UK", "British female"),
    "bf_isabella": ("UK", "British female, softer"),
    "bm_george": ("UK", "British male, mature"),
    "bm_fable": ("UK", "British male, storyteller"),
    "bm_lewis": ("UK", "British male, deeper"),
}

combined, sr = [], 24000
gap = np.zeros(int(0.6 * sr), np.float32)
for name, (accent, desc) in VOICES.items():
    lang = "en-gb" if accent == "UK" else "en-us"
    samples, sr = k.create(LINE, voice=name, speed=1.1, lang=lang)
    sf.write(OUT / f"{name}.wav", samples, sr)
    intro, _ = k.create(name.split("_")[1].title() + ".", voice=name, speed=1.0, lang=lang)
    combined += [intro, gap[: sr // 4], samples, gap]
    print(f"{name:12} {accent}  {desc}")

# A 50/50 blend of the two strongest voices, as an example of mixing.
blend = np.add(k.get_voice_style("af_heart") * 0.5, k.get_voice_style("af_bella") * 0.5)
samples, sr = k.create(LINE, voice=blend, speed=1.1, lang="en-us")
sf.write(OUT / "blend_heart_bella.wav", samples, sr)
print("blend_heart_bella  US  50/50 mix of heart and bella")

sf.write(OUT / "_all_voices.wav", np.concatenate(combined), sr)
print(f"\nwrote {OUT}")
