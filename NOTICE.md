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

**openWakeWord** (Apache 2.0) runs the "Hey Vyasa" wake word; its training notebook builds the model.
**Piper voices** (rhasspy/piper-voices) are downloaded when first used; each voice carries its own licence in its
model card.

