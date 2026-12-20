# Spooky download website

[The production website](https://getspooky.vercel.app/) is deployed by the Vercel project `getspooky` from `main` in `tiwarishivam-pixel/spooky-windows`. Keep the project root set to `website` with the Other preset. The static files need no build step or environment variables. Keep application code, signing files and API keys outside this directory.

The website links to the latest public `SpookySetup.exe` attachment in `tiwarishivam-pixel/spooky-releases`. No login, release page or JavaScript is required to download. The demonstration runs locally with fixed examples. The website never collects a key or captures a screen.

After a website change, check the [setup guide](https://getspooky.vercel.app/#setup), [key instructions](https://getspooky.vercel.app/#key) and the demo. Publishing desktop updates is a separate step. Publish the matching installer and signed `update.json` together as the latest public release. Verify the download leaves this page open and compare the downloaded installer with the signed manifest as described in the release guide.
