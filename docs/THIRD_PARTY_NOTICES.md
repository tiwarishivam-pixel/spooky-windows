# Third-party notices

Spooky ships with, or downloads on first launch, the components below. Their licences allow use in a paid product, on the condition that each licence text and copyright notice is passed on with it: the installer has to include this file and the Apache License 2.0 text (https://www.apache.org/licenses/LICENSE-2.0.txt).

| Component | Used for | Licence | Source |
|-----------|----------|---------|--------|
| Vosk (`vosk` 0.3.45) | Offline speech recognizer that hears "hey spooky" in hands-free mode | Apache License 2.0, Copyright Alpha Cephei Inc. | https://github.com/alphacep/vosk-api |
| Vosk model `vosk-model-small-en-us-0.15` | The English model that recognizer runs on; downloaded once on first launch or bundled in `models/` | Apache License 2.0, Copyright Alpha Cephei Inc. | https://alphacephei.com/vosk/models |
| LiveKit Python SDK (`livekit` 1.1.21), including WebRTC's audio processing | Echo cancellation, so Spooky never hears its own voice | Apache License 2.0, Copyright LiveKit, Inc.; WebRTC: BSD 3-Clause, Copyright The WebRTC project authors | https://github.com/livekit/python-sdks |

The other Python packages in `requirements.txt` have their own licences (PySide6/Qt and pynput are LGPL-3.0, which has its own conditions for bundling); check each one when building the installer.
