# Third-party notices

## Adapted components

Spooky includes code adapted from an MIT-licensed project. The original copyright and permission notice is preserved in [MIT-upstream.txt](../scripts/licenses/MIT-upstream.txt). The installer includes it alongside the Spooky license in the `licenses` folder.

## Dependencies

The following components are bundled with Spooky or installed when a user enables a feature. Include their copyright notices and applicable license terms in each distribution. The [Apache License 2.0](https://www.apache.org/licenses/LICENSE-2.0.txt) applies to the components marked below.

| Component | Used for | Licence | Source |
|-----------|----------|---------|--------|
| Vosk (`vosk` 0.3.45) | Offline speech recognizer that hears "hey spooky" in hands-free mode | Apache License 2.0, Copyright Alpha Cephei Inc. | https://github.com/alphacep/vosk-api |
| Vosk model `vosk-model-small-en-us-0.15` | The English model that recognizer runs on; downloaded on first use of hands-free mode or bundled in `models/` | Apache License 2.0, Copyright Alpha Cephei Inc. | https://alphacephei.com/vosk/models |
| LiveKit Python SDK (`livekit` 1.1.21), including WebRTC's audio processing | Optional local echo cancellation | Apache License 2.0, Copyright LiveKit, Inc.; WebRTC: BSD 3-Clause, Copyright The WebRTC project authors | https://github.com/livekit/python-sdks |
| [faster-whisper](https://github.com/SYSTRAN/faster-whisper) | Local multilingual speech recognition | MIT | https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE |
| [Whisper small](https://huggingface.co/Systran/faster-whisper-small) | Optional model downloaded from Hugging Face | MIT | https://github.com/openai/whisper/blob/main/LICENSE |
| [Silero VAD](https://github.com/snakers4/silero-vad) | Local detection of speech | MIT | https://github.com/snakers4/silero-vad/blob/master/LICENSE |

Other packages in [requirements.txt](../requirements.txt) have their own licenses. Review the exact Qt, PySide6, pynput and other dependency versions used by the build. Keep the [bundled license texts](../scripts/licenses/) and generated dependency notices with each distribution.

## Adding a dependency or asset

Record the upstream project, version, source URL, license and purpose in your pull request. Include required attribution and redistribution terms. Keep optional downloaded model licenses distinct from the license for the code that loads them. Check that the installer includes the applicable notices before publication.
