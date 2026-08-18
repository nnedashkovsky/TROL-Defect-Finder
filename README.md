# Contour Defect Finder

Drop a font in the browser. The page finds short steps and unexpected contour excursions and shows every one up close.

The file never leaves your machine. Analysis runs in the browser.

**Live use:** open this repository on GitHub Pages and drop in an `.otf`, `.ttf` or `.ttc`.

## Publish on GitHub Pages

1. Create a new repository and upload **every file in this folder**, including the hidden `.nojekyll` and the `cdf/` directory.
2. Settings → Pages → Build and deployment:
   - Source: **Deploy from a branch**
   - Branch: `main` (or `master`)
   - Folder: **/ (root)**
3. Wait a minute, then open `https://YOUR-USER.github.io/REPO-NAME/`

`.nojekyll` tells GitHub not to run Jekyll. Without it, Pages may skip files and the app will fail to load.

## What to expect

The first run downloads a Python runtime (Pyodide + fontTools), then the font is parsed locally. Recalculating with different thresholds is faster because the runtime stays in memory.
