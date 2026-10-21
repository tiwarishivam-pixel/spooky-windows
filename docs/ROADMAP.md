# Roadmap: from "sees and points" to "does it for you"

Phase 1, the Windows port of open-source Clicky, is done: Spooky hears you, sees every screen, answers out loud and points at things.

Phase 2 is the `spooky/actions/` package: Spooky acts on the PC instead of only pointing.

## Phase 2 sketch

1. **Action tools for Claude.** Define tools such as `click(x, y)`, `type_text(text)`, `press_keys(keys)`, `scroll`, `open_app(name)` and `wait`. Run them with pyautogui / Win32 `SendInput`. The `[POINT]` coordinate mapping in `ai/point_tag_parser.py` already turns screenshot pixels into real screen positions, which is the same problem a `click` tool has.
2. **Agent loop.** Screenshot → Claude picks a tool → run it → new screenshot → repeat until done. Use the Anthropic SDK's tool runner, or Claude's computer-use toolset, rather than parsing tags.
3. **UI Automation for precision.** Read the accessibility tree (`pywinauto` / `uiautomation`) so Claude can target buttons by name instead of guessing pixels.
4. **Safety first.** Confirm out loud before anything irreversible (sending, deleting, buying, submitting). Add a global "stop" hotkey, and show every action in the buddy's bubble before it runs.
5. **"heyclicky agent" style background tasks.** Long research or build jobs run in the background and report back.

## Other open items

- Windows installer / single-file build (PyInstaller or Nuitka) and auto-update (the original used Sparkle on macOS).
- Replace the onboarding video with a Windows one.
- Optional: show streaming reply text in the bubble (the original hides it too).
