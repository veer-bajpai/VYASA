# Notices

Vyasa reuses ideas and small pieces of code from:

**jarvis** by Muhammad (Theycallmeinsane), https://github.com/Theycallmeinsane/jarvis, MIT License,
Copyright (c) 2026 Muhammad (Theycallmeinsane). Used in: `vyasa/voice/tts.py` (clean_for_speech, the Windows voice
fallback), `vyasa/voice/presets.py` (voice presets), `vyasa/voice/io.py` (wake-word tail filter, barge-in by wake
word, no follow-up while music plays), `vyasa/voice/media.py` (ducking), `vyasa/voice/wake_test.py` (wake-word
meter), `vyasa/core/orchestrator.py` ("One moment."). The MIT licence text:

> Permission is hereby granted, free of charge, to any person obtaining a copy of this software and associated
> documentation files (the "Software"), to deal in the Software without restriction, including without limitation
> the rights to use, copy, modify, merge, publish, distribute, sublicense, and/or sell copies of the Software, and
> to permit persons to whom the Software is furnished to do so, subject to the following conditions:
>
> The above copyright notice and this permission notice shall be included in all copies or substantial portions of
> the Software.
>
> THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR IMPLIED, INCLUDING BUT NOT LIMITED TO
> THE WARRANTIES OF MERCHANTABILITY, FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
> AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER LIABILITY, WHETHER IN AN ACTION OF
> CONTRACT, TORT OR OTHERWISE, ARISING FROM, OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER
> DEALINGS IN THE SOFTWARE.

**urPal** by Sh1fuIs, https://github.com/Sh1fuIs/urPal, GPL-3.0. Design reference only for `ui/island` (an island at
the top of the screen, Home / History / Library / Autopilot, approval cards, Old / New file sheets). No urPal code
or assets are included.

**Silero VAD** v5 (MIT, Copyright (c) 2020-present Silero Team), https://github.com/snakers4/silero-vad: the
speech detector in `vyasa/voice/listening.py`; `vyasa setup-listening` takes `silero_vad.onnx` from its PyPI package.

**Smart Turn v3** by Daily / Pipecat (BSD 2-Clause, Copyright (c) 2024-2026 Daily),
https://github.com/pipecat-ai/smart-turn: the end-of-turn model, downloaded from Hugging Face
(pipecat-ai/smart-turn-v3). Its Whisper-style log-mel features in `vyasa/voice/listening.py` are adapted from
Pipecat's `_whisper_features.py` (BSD 2-Clause), itself derived from Hugging Face Transformers (Apache 2.0).
Redistribution of that code keeps this notice: "Redistribution and use in source and binary forms, with or without
modification, are permitted provided that the following conditions are met: 1. Redistributions of source code must
retain the above copyright notice, this list of conditions and the following disclaimer. 2. Redistributions in
binary form must reproduce the above copyright notice, this list of conditions and the following disclaimer in the
documentation and/or other materials provided with the distribution." Provided "as is", without warranty.

**openWakeWord** (Apache 2.0) runs the "Hey Vyasa" wake word; its training notebook builds the model.
**Piper voices** (rhasspy/piper-voices) are downloaded when first used; each voice carries its own licence in its
model card.
