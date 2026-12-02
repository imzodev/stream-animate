# Third-party notices

Saidcue's own source code is MIT licensed (see `LICENSE`).

The voice assistant's speech (text-to-speech) uses the components below.
Two of them are licensed under the **GNU General Public License v3**, so
the Saidcue installer, which bundles them, is distributed under the terms
of the GPL v3 (full text in `GPL-3.0.txt`). Saidcue's complete source code
is available at https://github.com/imzodev/stream-animate.

| Component | Used for | License | Source |
|---|---|---|---|
| espeak-ng (via `espeakng-loader`) | Turning text into phonemes | GPL-3.0-or-later | https://github.com/espeak-ng/espeak-ng |
| phonemizer | Calling espeak-ng from Python | GPL-3.0 | https://github.com/bootphon/phonemizer |
| kokoro-onnx | Running the Kokoro voice | MIT | https://github.com/thewh1teagle/kokoro-onnx |
| Kokoro-82M model and voices (downloaded on first use, not bundled) | The voice itself | Apache-2.0 | https://huggingface.co/hexgrad/Kokoro-82M |
| ONNX Runtime | Running the model on the CPU | MIT | https://github.com/microsoft/onnxruntime |
