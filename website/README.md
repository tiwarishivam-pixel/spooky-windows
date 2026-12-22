# Spooky download site

The [live site](https://getspooky.vercel.app/) is a static page. Its demo uses sample content locally. The site does not request a personal API key or capture the visitor's screen.

## Preview locally

From the repository root on Windows, serve only the website directory.

```powershell
py -3.12 -m http.server 8000 --bind 127.0.0.1 --directory website
```

Visit [the local preview](http://127.0.0.1:8000/). Stop the server with **Ctrl + C**.

## Review checklist

- Check the header, demo, setup steps, FAQ and keyboard navigation on desktop and narrow screens.
- Verify every download button works without JavaScript and points to [the latest installer](https://github.com/tiwarishivam-pixel/spooky-releases/releases/latest/download/SpookySetup.exe).
- Keep signing files, private configuration and app credentials out of this directory. Use fictional examples in demos.
- Check the [setup](https://getspooky.vercel.app/#setup) and [key instructions](https://getspooky.vercel.app/#key) after deployment.

The Vercel project uses the `website` directory from `main` and the Other preset. It needs no build command or environment variables. Desktop updates use the [release process](../docs/RELEASING.md) independently of web deployments.
