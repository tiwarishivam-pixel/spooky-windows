# Roadmap

[Version 1.3.0](../CHANGELOG.md) includes interactive lessons, visual replay and step-by-step guidance across visible apps. This roadmap records priorities for discussion. It makes no delivery or release-date commitments.

## Where help matters most

| Priority | A useful contribution | Evidence of improvement |
| --- | --- | --- |
| Pointer accuracy | Reproduce a target drifting after scrolling an inner pane or moving between monitors. | A synthetic regression case with scaling, window bounds and expected position. |
| Privacy | Explore capture of one selected display and a text-only question mode. | Tests cover previous screenshots, follow-ups, crops, shared context and cancellation. |
| Accessibility | Improve keyboard navigation of the board, model selection and lesson timeline. | A complete lesson can be opened, reviewed and closed using only the keyboard. |
| Speech | Investigate missed wake phrases, delayed interruption and recovery after a microphone disconnect. | Compare cold and warm starts. Record CPU, language and device class without private audio. |
| Distribution | Verify older-version upgrades on clean Windows profiles and work toward Windows publisher signing. | Test startup settings, preferences, model reuse, removal and recovery. The maintainer handles signing. |

## Ideas that need design discussion

- Searchable lesson and task history with explicit retention and deletion controls.
- Clearer plans and progress for research jobs, including interruption and recovery.
- Localized controls and onboarding, starting with terminology reviewed by native speakers.
- Optional exports to connected services, with narrow permissions and review before sending data.

[Propose a feature](https://github.com/tiwarishivam-pixel/spooky-windows/issues/new?template=feature.yml) with an example request, expected result and privacy implications. Check the [contributor guide](../CONTRIBUTING.md) before starting a large change.
