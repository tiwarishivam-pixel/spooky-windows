"""
Short teaching notes for the apps and sites people most often ask about on
Windows, selected using the foreground window. They describe where things live and which controls to use,
so a step points at the tab to open first rather than a control that isn't showing.

Only the app's notes go to Claude, and only for apps listed here; the window
title is used on the PC to pick them and is never sent.

The notes are written for current versions, and apps change, so the prompt
tells Claude that the screen wins whenever they disagree.
"""

import re
from dataclasses import dataclass

BROWSER_PROCESS_NAMES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
# Windows Store apps, Settings among them, all run under this one host; their title tells them apart.
STORE_APP_HOST_PROCESS_NAME = "applicationframehost.exe"

_TITLE_SEPARATOR_PATTERN = re.compile(r"\s+[-–—·|]\s+")
_BROWSER_NAME_SEGMENTS = {
    "google chrome", "microsoft edge", "mozilla firefox", "brave", "opera", "vivaldi", "firefox", "chrome",
}
# Edge and Chrome put the profile in the title, after the page.
_PROFILE_SEGMENT_PATTERN = re.compile(r"^(personal|work|school|profile \d+)$")
_MORE_TABS_PATTERN = re.compile(r" and \d+ more (page|tab)s?$")


@dataclass(frozen=True)
class AppTeachingNotes:
    app_name: str
    notes: str
    process_names: tuple[str, ...] = ()
    # The last part of a browser tab's title on this site, like "Budget - Google Sheets".
    site_names: tuple[str, ...] = ()
    # Sites that put their name first instead, like "GitHub - owner/repo".
    site_title_prefixes: tuple[str, ...] = ()
    # Windows Store apps: the window's whole title.
    store_app_titles: tuple[str, ...] = ()


ALL_APP_TEACHING_NOTES = (
    AppTeachingNotes(
        "Microsoft Excel",
        "ribbon tabs: home (conditional formatting, format as table), insert (pivot table, charts), formulas, data (sort, filter, text to columns, remove duplicates, data validation), view (freeze panes). when the window is narrow, ribbon groups collapse into a single dropdown, so look before pointing. in a formula, f4 cycles a reference through absolute and relative. double-clicking a column's right border fits its width. xlookup only exists in 2021 and 365; older versions need vlookup. changing a tab is its own step: point at the tab first if its controls aren't showing.",
        process_names=("excel.exe",),
    ),
    AppTeachingNotes(
        "Microsoft Word",
        "ribbon tabs: home (styles, paragraph marks), insert (tables, pictures, page numbers, header and footer), layout (margins, orientation, columns, breaks), references (table of contents, citations), review (track changes, comments). a table of contents only works from heading styles, so check those first. odd spacing is usually explained by turning on the paragraph marks button on the home tab. headers open by double-clicking the top of the page.",
        process_names=("winword.exe",),
    ),
    AppTeachingNotes(
        "Microsoft PowerPoint",
        "ribbon tabs: home (new slide, layout), insert, design (themes, designer), transitions, animations, slide show, view (slide master). f5 presents from the start, shift + f5 from the current slide. changes meant for every slide belong in view, slide master. animations act on what is selected, so select the object first.",
        process_names=("powerpnt.exe",),
    ),
    AppTeachingNotes(
        "Microsoft Outlook",
        "two very different versions exist. classic outlook has a file tab and a full ribbon: signatures in file, options, mail; rules in file, manage rules and alerts. new outlook looks like the website with a settings gear at the top right: signatures in settings, accounts; rules in settings, mail. check which one is on screen before giving steps. the schedule option in new outlook is the arrow next to send.",
        process_names=("outlook.exe", "olk.exe"),
    ),
    AppTeachingNotes(
        "Microsoft OneNote",
        "the hierarchy is notebook, then section, then page. notebook picker at the top left, sections as tabs, pages in a list beside them. notes save by themselves, so there is no save button to look for.",
        process_names=("onenote.exe",),
    ),
    AppTeachingNotes(
        "Microsoft Teams",
        "the left rail has chat, teams, calendar and more. settings are behind the three dots beside the profile picture at the top right. in a meeting the controls are along the top of the meeting window: camera, mic, share, more. recording is under more, and may be turned off by the organisation.",
        process_names=("ms-teams.exe", "teams.exe"),
    ),
    AppTeachingNotes(
        "File Explorer",
        "on windows 11 the toolbar has new, cut, copy, rename, share, delete, sort and view, and the right-click menu is shortened: show more options opens the old one. view, show has file name extensions and hidden items. ctrl + shift + c copies a file's full path. compress to zip file is on the right-click menu. on windows 10 there is a ribbon with home, share and view tabs instead.",
        process_names=("explorer.exe",),
    ),
    AppTeachingNotes(
        "Windows Settings",
        "on windows 11 the categories run down the left: system, bluetooth and devices, network and internet, personalisation, apps, accounts, time and language, gaming, accessibility, privacy and security, windows update. the search box at the top left finds any setting. on windows 10 the home page is a grid instead.",
        store_app_titles=("settings",),
        process_names=("systemsettings.exe",),
    ),
    AppTeachingNotes(
        "Task Manager",
        "on windows 11 the pages are icons down the left: processes, performance, app history, startup apps, users, details, services. end task is at the top right after selecting a row. warn before ending anything the user doesn't recognise, because system processes can log them out or crash the pc.",
        process_names=("taskmgr.exe",),
    ),
    AppTeachingNotes(
        "a terminal",
        "ctrl + c stops what is running rather than copying, unless text is selected. ctrl + v pastes in windows terminal; in the old console a right click pastes. explain what a command does before the user runs it, and warn before anything that deletes or can't be undone. never ask them to paste something they don't understand.",
        process_names=("windowsterminal.exe", "powershell.exe", "pwsh.exe", "cmd.exe"),
    ),
    AppTeachingNotes(
        "Visual Studio Code",
        "the activity bar on the far left has explorer, search, source control, run and debug, and extensions. ctrl + shift + p opens the command palette, which can do almost anything by name. ctrl + p jumps to a file. ctrl + ` opens the terminal. the python interpreter is chosen in the status bar at the bottom right. problems show in a panel beside the terminal.",
        process_names=("code.exe",),
    ),
    AppTeachingNotes(
        "Adobe Photoshop",
        "tools down the left, the options for the chosen tool along the top, panels on the right (layers is the one that matters most). most confusion comes from the wrong layer being selected, so check that first. ctrl + t is free transform, select, subject makes a quick selection, image, image size resizes, file, export, export as saves for the web.",
        process_names=("photoshop.exe",),
    ),
    AppTeachingNotes(
        "Adobe Premiere Pro",
        "four areas: source at the top left, program at the top right, project at the bottom left, timeline at the bottom right. v is the selection tool, c the razor. export is the export tab at the top left, or ctrl + m. if clips drop in the wrong place, check the track targeting on the timeline's left edge.",
        process_names=("adobe premiere pro.exe",),
    ),
    AppTeachingNotes(
        "DaVinci Resolve",
        "the pages run along the very bottom: media, cut, edit, fusion, color, fairlight, deliver. exporting only happens on the deliver page, and a job has to be added to the render queue before it starts.",
        process_names=("resolve.exe",),
    ),
    AppTeachingNotes(
        "CapCut",
        "media and effects are at the top left, the preview in the middle, settings for the selected clip on the right, the timeline along the bottom. export is at the top right. many effects are paid and marked, so say so before leading the user to one.",
        process_names=("capcut.exe",),
    ),
    AppTeachingNotes(
        "OBS Studio",
        "scenes and sources are the docks at the bottom left, the audio mixer in the middle, start streaming, start recording and settings at the bottom right. add a source with the plus under sources. a black preview usually means the wrong capture type: try display capture instead of game capture. where recordings go is in settings, output.",
        process_names=("obs64.exe", "obs32.exe"),
    ),
    AppTeachingNotes(
        "Zoom",
        "in a meeting the controls are along the bottom: mute, video, participants, share screen, record. they hide when the mouse is still. settings are behind the gear at the top right of the home window.",
        process_names=("zoom.exe",),
    ),
    AppTeachingNotes(
        "Slack",
        "channels and direct messages in the left sidebar, threads open on the right. ctrl + k jumps to anything. preferences are in the menu behind the profile picture.",
        process_names=("slack.exe",),
        site_names=("slack",),
    ),
    AppTeachingNotes(
        "Discord",
        "servers down the far left, channels next to them, user settings behind the gear at the bottom left beside the username. server settings are in the menu on the server's name at the top left.",
        process_names=("discord.exe",),
    ),
    AppTeachingNotes(
        "Power BI Desktop",
        "the icons on the far left switch between report, table and model views. visualizations and data panes are on the right. home, transform data opens power query for cleaning data. publish is on the home tab and needs a signed-in account.",
        process_names=("pbidesktop.exe",),
    ),
    AppTeachingNotes(
        "TallyPrime",
        "tally is run from the keyboard, and the gateway of tally is the home screen. alt + g is go to. in accounting vouchers: f4 contra, f5 payment, f6 receipt, f7 journal, f8 sales, f9 purchase. ctrl + a accepts a screen and esc goes back. the buttons on the right edge show the keys for the current screen, so read them from there. say the key to press as well as pointing.",
        process_names=("tally.exe", "tallyprime.exe"),
    ),
    AppTeachingNotes(
        "AutoCAD",
        "the command line at the bottom is the real interface: commands are typed and then confirmed with enter. esc cancels, and enter on an empty line repeats the last command. z then e zooms to show everything. the ribbon holds the same commands, so offer whichever fits.",
        process_names=("acad.exe",),
    ),
    AppTeachingNotes(
        "Blender",
        "what the keys do depends on where the mouse is, so say which area to hover over. tab switches object and edit mode, g moves, r rotates, s scales, shift + a adds, n opens the side panel. the middle mouse button orbits. render settings are in the properties editor on the right.",
        process_names=("blender.exe",),
    ),
    AppTeachingNotes(
        "Figma",
        "layers on the left, design and prototype tabs on the right, tools in the toolbar along the bottom. f makes a frame, r a rectangle, t text, shift + a adds auto layout. share is at the top right. the properties on the right change with what is selected, so select first.",
        process_names=("figma.exe",),
        site_names=("figma",),
    ),
    AppTeachingNotes(
        "Canva",
        "the panel down the left has design, elements, text, uploads and apps. a toolbar for the selected item appears above the page. share at the top right holds download. a crown marks paid items, so say so before leading the user to one.",
        process_names=("canva.exe",),
        site_names=("canva",),
    ),
    AppTeachingNotes(
        "Notion",
        "typing a forward slash on an empty line lists every block. the sidebar on the left has pages, share is at the top right, and the three dots beside it hold page options. a database's views and filters are along its top edge, and appear on hover.",
        process_names=("notion.exe",),
        site_names=("notion",),
    ),
    AppTeachingNotes(
        "Gmail",
        "compose is at the top left. the gear at the top right has see all settings, where filters and signatures live. the arrow next to send has schedule send. the search box has a filter button at its right end for searching by sender or date.",
        site_names=("gmail",),
    ),
    AppTeachingNotes(
        "Google Sheets",
        "menus along the top: view has freeze, data has create a filter and data validation, insert has pivot table and chart, format has conditional formatting. share is at the top right. unlike excel there is no ribbon, so name the menu and then the item.",
        site_names=("google sheets",),
    ),
    AppTeachingNotes(
        "Google Docs",
        "menus along the top: insert has table of contents, tools has voice typing, file has version history. the pencil at the top right switches between editing and suggesting. share is at the top right.",
        site_names=("google docs",),
    ),
    AppTeachingNotes(
        "Google Slides",
        "menus along the top: slide has apply layout and transition, insert has animation, view has theme builder. slideshow is at the top right, beside share.",
        site_names=("google slides",),
    ),
    AppTeachingNotes(
        "Google Drive",
        "new at the top left uploads or creates. right-clicking a file has share, download and organise. storage is at the bottom of the left sidebar.",
        site_names=("google drive",),
    ),
    AppTeachingNotes(
        "Instagram",
        "Distinguish message requests in the inbox from follow requests in notifications. "
        "If the context is ambiguous, ask which. Follow the visible labels one at a time. "
        "Verify the section heading or empty state. Never open a message or accept a request just to locate it.",
        site_names=("instagram",),
        store_app_titles=("instagram",),
    ),
    AppTeachingNotes(
        "YouTube",
        "the gear on the video has quality, speed and captions. create at the top right uploads, and managing a channel happens in youtube studio. if the player is showing an ad, its controls will be limited.",
        site_names=("youtube", "youtube studio"),
    ),
    AppTeachingNotes(
        "GitHub",
        "a repository's tabs run along the top: code, issues, pull requests, actions, settings. the green code button has the clone link. settings only appear for people with access. the go to file button and pressing t find a file.",
        site_names=("github",),
        site_title_prefixes=("github",),
    ),
    AppTeachingNotes(
        "a web browser",
        "the menu is at the top right: three dots in chrome and edge, three lines in firefox. ctrl + l goes to the address bar, ctrl + shift + t reopens a closed tab, ctrl + j opens downloads, and extensions are behind the puzzle icon. never ask the user to type a password or card number where you can see it.",
        process_names=tuple(BROWSER_PROCESS_NAMES),
    ),
)

_NOTES_BY_PROCESS_NAME = {
    process_name: app_notes for app_notes in ALL_APP_TEACHING_NOTES for process_name in app_notes.process_names
}
_NOTES_BY_SITE_NAME = {site_name: app_notes for app_notes in ALL_APP_TEACHING_NOTES for site_name in app_notes.site_names}
_NOTES_BY_SITE_PREFIX = {
    site_prefix: app_notes for app_notes in ALL_APP_TEACHING_NOTES for site_prefix in app_notes.site_title_prefixes
}
_NOTES_BY_STORE_APP_TITLE = {
    window_title: app_notes for app_notes in ALL_APP_TEACHING_NOTES for window_title in app_notes.store_app_titles
}


def _browser_title_segments(window_title: str) -> list[str]:
    """The title's parts with the browser's own name and the profile taken off the end."""
    segments = [segment.strip().lower() for segment in _TITLE_SEPARATOR_PATTERN.split(window_title.strip())]
    while segments and (segments[-1] in _BROWSER_NAME_SEGMENTS or _PROFILE_SEGMENT_PATTERN.match(segments[-1])):
        segments.pop()
    if segments:
        segments[-1] = _MORE_TABS_PATTERN.sub("", segments[-1])
    return segments


def find_app_teaching_notes(process_name: str, window_title: str) -> AppTeachingNotes | None:
    lowercase_process_name = process_name.lower()
    if lowercase_process_name == STORE_APP_HOST_PROCESS_NAME:
        return _NOTES_BY_STORE_APP_TITLE.get(window_title.strip().lower())
    if lowercase_process_name in BROWSER_PROCESS_NAMES:
        segments = _browser_title_segments(window_title)
        if segments:
            # Only the end of the title names the site: "gmail - Google Search" is not Gmail.
            site_notes = _NOTES_BY_SITE_NAME.get(segments[-1]) or _NOTES_BY_SITE_PREFIX.get(segments[0])
            if site_notes is not None:
                return site_notes
    return _NOTES_BY_PROCESS_NAME.get(lowercase_process_name)


def describe_app_notes_for_claude(app_notes: AppTeachingNotes) -> str:
    return f"notes on the app in front, {app_notes.app_name}: {app_notes.notes}"
