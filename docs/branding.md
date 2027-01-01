# Branding guide

Every instance can look like the company that runs it. An administrator sets this under **Settings → Branding**. There's nothing to rebuild or redeploy, and nothing company-specific belongs in the repository.

## The short version

1. Upload your logo. SVG is best.
2. Pick your color from the suggestions under **From your logo**, or paste its hex value.
3. Check the light and dark previews, then choose **Save branding**.

That's enough for a complete theme in both modes. Everything below is optional.

## What you can set

| Setting | Notes |
|---|---|
| **Logo** | The full version with the company's name. One version for light backgrounds, one for dark. |
| **Symbol** | The small square mark, used in the collapsed sidebar and the browser tab. Without one, the tab shows an initial in your color. |
| **Recolor for the other background** | If you have only one version, this turns its dark parts light and keeps the hue. Good for one-color logos. Upload a real second version if you have it. |
| **Brand color** | Separate for light and dark mode. Dark mode uses the light one until you set its own. |
| **Backgrounds and text** | Page, panels and text per mode, for brands with their own neutrals. |
| **Sidebar** | Like the page, always dark, or your brand color. |
| **Typeface** | Eight choices that ship with the app, or your own WOFF2 file (up to 2 MB). Check that its license allows web use. |
| **Corners** | Square, slight, medium or round. |
| **Product name and sign-in message** | What people call the tool, and one line on the sign-in page. |
| **Light and dark mode** | The mode people start with, and whether they can switch. |

Images can be SVG, PNG, WebP or JPEG, up to 1 MB.

## What happens to your colors

Your brand color is used **exactly as you gave it** on buttons and other solid areas. The text on it turns black or white, whichever can be read.

Few brand colors can also be read as text on both white and black. For links, icons and focus outlines, the app uses the nearest shade that can. If you ask for a background, panel or text color that can't work in its mode, it's moved only as far as needed. The editor lists each of these changes, with the color you asked for and the one used.

The result always meets WCAG 2.2 AA contrast (4.5:1 for text, 3:1 for outlines of controls). You can't save a theme that's hard to read.

Status colors (success, warning, error, information) aren't part of branding. An overdue badge means the same thing in every instance.

The editor warns when a good part of a logo would disappear into a background. It compares colors, so check the previews too.

## Who sees what

- Only administrators can change branding. Others who can open settings see it read-only.
- Logos, fonts, the product name and the sign-in message appear on the sign-in page, so **anyone who can reach that page can see them**. Uploads you haven't saved stay private.
- Each change is recorded in the audit log: who, when and which parts.
- Logos and fonts are stored with the other files, and the rest is in the database, so the normal [backup](operations/backup-restore.md) covers both.

## For developers

- `backend/sqp/branding/theme.py` turns a few colors into the full set of tokens. It's the only place that does: the live preview asks the same code. `REQUIRED` in that file lists every color pair that must be readable, and tests check it against many generated brands.
- `GET /api/branding/theme.css` is loaded before the first paint, so there's no flash of the default theme. It overrides the defaults in `frontend/src/styles/tokens.css`.
- Use `brand` with `brand-fg` for solid areas and `accent` for text, icons and outlines. Never put a raw color in a component, or it won't follow the branding.
- To add a typeface, add its `@fontsource-variable` package, import it in `frontend/src/styles/fonts.css`, and list it in `backend/sqp/branding/config.py` and in the editor's `FONTS`.
