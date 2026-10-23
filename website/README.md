# hellospooky website

A static site (`index.html`, `styles.css`, `script.js`, `favicon.svg`): no build step.

## Preview on your PC

```bash
python -m http.server 8765 --directory website
```

Then open http://localhost:8765.

## Put it live

Any static host works. Cloudflare Pages fits, since the worker proxy is already on Cloudflare:

1. In the Cloudflare dashboard: Workers & Pages, then Create, then Pages, then "Upload assets".
2. Name the project `hellospooky` and upload the `website` folder. It goes live at `https://hellospooky.pages.dev`.
3. To use your own domain (for example `hellospooky.com`), buy it, then add it under the project's Custom domains.

## The download button

Every download button links to:

```
https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe
```

That address always serves the newest release, so the site never needs editing for a new version. For it to work:

1. Create a public GitHub repository named `spooky-releases` (the app's own code stays private in `spooky-windows`).
2. For each version, create a release there and attach the installer, named exactly `SpookySetup.exe`.

To host the installer somewhere else, replace that address in `index.html` (it appears four times; search for `SpookySetup.exe`).

## Before launch

- Prices and plan limits are in the `pricing` section of `index.html`. Pro shows "Coming soon" until payments exist.
- The FAQ describes hands-free listening for "hey spooky" on the PC, and Windows' "More info, Run anyway" prompt for an installer that isn't code-signed yet. Update those answers if that changes.
