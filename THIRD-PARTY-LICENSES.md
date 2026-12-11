# Third-party licenses

stt-wrapper itself is MIT-licensed (see [LICENSE](LICENSE)). It depends on the following
third-party components. None are modified; they are used unmodified via pip.

| Component | Used for | License |
| --- | --- | --- |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Speech-to-text engine | MIT |
| [CTranslate2](https://github.com/OpenNMT/CTranslate2) | Inference runtime (via faster-whisper) | MIT |
| [numpy](https://numpy.org/) | Audio buffer math | BSD-3-Clause |
| [sounddevice](https://pypi.org/project/sounddevice/) | Microphone capture | MIT |
| [soundfile](https://pypi.org/project/soundfile/) | Audio I/O (via libsndfile) | BSD-3-Clause |
| [libsndfile](https://github.com/libsndfile/libsndfile) | Audio codec backend (via soundfile) | LGPL-2.1-or-later |
| [cffi](https://pypi.org/project/cffi/) | Foreign-function interface (via soundfile) | MIT |
| [nvidia-cublas-cu12](https://developer.nvidia.com/cublas) | CUDA BLAS runtime for GPU inference | NVIDIA Software License (proprietary, redistributed by NVIDIA in the wheel) |
| Whisper model weights (`large-v3-turbo`, `small.en`) | Transcription models | MIT (OpenAI, via Hugging Face) |
| [AutoHotkey](https://www.autohotkey.com/) | Client script runtime (not bundled; user installs) | GPL-2.0-or-later (runtime only — stt-wrapper is not a derivative and is not distributed with it) |

Notes:

- `nvidia-cublas-cu12` is pulled in by pip as a dependency of the CUDA stack. It is NVIDIA's
  proprietary runtime; using it is governed by the NVIDIA CUDA Toolkit / cuBLAS license terms,
  not by this project's MIT license.
- libsndfile is LGPL; soundfile links it dynamically, so no relinking obligation arises for
  this project.
- Model weights are downloaded at runtime from Hugging Face and are not part of this repository.