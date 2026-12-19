# Spooky for Windows

The goal is an open-source screen companion that works with a personal Anthropic API key. See the [feature inventory](CAPABILITIES.md) for current limitations and release tests. See the [architecture](ARCHITECTURE.md) for implementation details.

## 1. Release the personal-key build

- Test the installer on a clean Windows profile with no Python and no environment credentials. Test upgrades from the prior installer. Confirm the download page serves only the reviewed `SpookySetup.exe`.
- Exercise verification, revocation, replacement, no network, insufficient Anthropic balance and a missing Windows voice. Confirm the user can ask by typing before downloading speech.
- Run live audio benchmarks on a low-end laptop and one current desktop. Publish the CPU, mic type, speech languages and cold or warm state with results. Keep missed wake-ups separate from recognition errors.
- Verify valid licensing and notices, code signing, uninstall and a rollback path. Review public repository history for secrets before changing visibility. Retire any obsolete hosted services separately with the owner.

## 2. Verify screen guidance and voice

- Run the FL Studio, anatomy and step-by-step scenarios at multiple monitor scales. Measure the first meaningful answer and pointer accuracy. Keep the existing two-dimensional tools and improve tracking within individual scrolling panes.
- Check source language and voice coverage using real multilingual speakers. Improve interruption through speakers, ending a turn after a natural pause, and fallback when a microphone fails.
- Validate dictation against names and visible terms without uploading additional screen context silently. Expand app notes based on task failures.

## 3. Extend research and task management

- Keep local CSV and Markdown results, add searchable task history, follow-up conversations, attachments, previews and better progress for jobs that survive restarts.
- Prototype editable plans and user-selected suggestions. Keep automatic screen monitoring opt-in. Evaluate a separate, consent-based Google Sheets export with narrow access.
- Prototype user-rotatable 3D scenes, labeled parts and referenced images. Test keyboard accessibility and reduced motion.
- Localize the Windows interface and the guided tour. Add measured release updates, optional profiles and per-application preferences.

The product has no built-in paid tiers. Users pay their API provider directly. No live service changes or public releases are implied by this roadmap.
