# Azazie product pages

Open a product page on `https://www.azazie.com/products/…`, choose a color and size if you want them reported, and run [Read product metadata](recipes/read-product-metadata.json). The recipe only reads the page. It does not click, select a color or size, or add anything to the bag. It runs only below `/products/`.

## Outputs

Each list output is `[]` when the page does not show that element. Rows have the shape `{text, attributes}`.

| Output | Source on the page | Example (synthetic) |
| --- | --- | --- |
| `heading` | The product heading's rendered text: style name, any label sticker, then the color and description line. | `"Azazie Example Stretch\nRose A-Line Chiffon Dress"` |
| `labels` | Label stickers inside the heading, by `aria-label`. Use them to tell a sticker apart from the style name. | `[{text:"Stretch",attributes:{"aria-label":"Label: Stretch"}}]` |
| `color` | The color picker's selected color, as text and as the picker's `aria-label`. | `[{text:"Rose",attributes:{"aria-label":"Color selection, collapsed, selected Rose"}}]` |
| `special-size` | The active Classic or Pleated tab, if the product has one. Azazie reviews call this option “Special Size”. | `[{text:"Classic",attributes:{}}]` |
| `size` | The selected size. Empty until someone picks a size, when the size menu shows “Select A Size”. | `[{text:"A4",attributes:{}}]` |
| `try-on` | The “Try Before You Buy” link. Azazie puts its own style key, color key and, after a size is picked, size key in this link. | `https://www.azazie.com/products/sample-bridesmaids?style=azazie-example-bridesmaid-dress&color=rose&size=a4` |
| `reviews` | The “see more reviews” link. Its path repeats the product page's slug and numeric ID. | `https://www.azazie.com/reviews/azazie-example-rose-a-line-chiffon-floor-length-bridesmaid-dress/10000001` |

Read the identifiers from these links as the page gives them. The recipe does not parse or derive values.

## What this recipe does not return

- **SKU or variant ID.** None was rendered on the product page we checked. There was no JSON-LD block. The runtime can't read page metadata or hidden elements.
- **Brand as its own field.** The page shows no separate brand element. The brand appears only as part of `heading` text.
- **Designer or collaboration.** We found no rendered designer or collaboration field. Collaboration product links found in search returned Azazie's “page not found” view. If a collaboration name is shown, it appears only in `heading`.
- **Source URL.** A run result contains only the outputs above. Use the URL of the tab you selected, which `browser-recipes tabs` lists, or the `reviews` link, which repeats the product slug and ID.

## Failures

A page with no product heading fails at the first step with `TARGET_UNAVAILABLE`. This includes Azazie's “page not found” view and the Cloudflare verification page. A tab outside `/products/` fails with `PATH_NOT_ALLOWED`. Grant `https://www.azazie.com` in Settings.

## Verification

On November 29, 2026, we examined the markup of one public Azazie bridesmaid product page in an isolated Chromium profile with no account. A size was selected locally in that tab only. All selectors come from that page. The recipe then ran through the runtime's `executeDom` on synthetic markup that copies that structure, with no size selected and with size A4 selected. The run also covered a category path and a removed product. The recipe has not yet been run through the extension and native bridge on a live Azazie tab.
