# Static website deployment

This folder contains a static project showcase and an unchanged copy of the controlled buggy storefront. It has no backend, API keys, dependency installation, or build step. It does not run Streamlit, Playwright, or Ollama.

## Cloudflare Pages (Git integration)

- Repository: `purveshpatil41/ReproAI`
- Production branch: `main`
- Framework preset: **None**
- Root directory: **`website`**
- Build command: **`exit 0`**
- Build output directory: **`.`** (relative to `website`)
- Environment variables / secrets: **none**

Publish only the contents of `website/`, never the whole repository. With these settings the landing page is `/` and the separate interactive storefront is `/demo/`. A top-level `404.html` prevents missing routes from silently falling back to the landing page.

Alternative configuration: repository root as the root directory, `exit 0` as the build command, and `website` as the build output directory. Use one configuration consistently.

See the official [Cloudflare Pages static HTML guide](https://developers.cloudflare.com/pages/framework-guides/deploy-anything/) and [build configuration reference](https://developers.cloudflare.com/pages/configuration/build-configuration/).

## Local preview

From the repository root:

```powershell
python -m http.server 8080 --bind 127.0.0.1 --directory website
```

Open `http://127.0.0.1:8080/` and `http://127.0.0.1:8080/demo/`.

The landing page uses relative assets and works without JavaScript. A small optional script switches between two recorded screenshots. Both screenshots are explicitly simulated evidence, not live model results. The store is a manual demo; add headphones and keyboard, apply SAVE20, and remove headphones to observe $44 actual versus $64 expected. Refresh the store to reset.

The three files in `demo/` must remain byte-for-byte copies of `demo_site/` until an intentional update is approved. No models are downloaded and no inference calls are made by this site.
