# Adrianna Papell product pages

Open a product page on `https://www.adriannapapell.com/products/…` and run [Read product metadata](recipes/read-product-metadata.json). To get the style number, open the page's **DESIGN & FIT** section first. To report a particular size, choose it on the page. The recipe only reads the page. It doesn't click, choose a size, or add anything to the cart. It runs only below `/products/`.

## Outputs

`title` is text. Each other output is a list of `{text, attributes}` rows, and `[]` when the page doesn't show that element.

| Output | Source on the page | Example (synthetic) |
| --- | --- | --- |
| `title` | The product name above the price. The page's `<h1>` is hidden, so the recipe reads this visible name instead. | `"Example Sateen Gown In Blue Multi"` |
| `vendor` | The store's vendor link above the name, with its collection link. | `[{text:"Adrianna by Adrianna Papell",attributes:{href:"https://www.adriannapapell.com/collections/adrianna-by-adrianna-papell"}}]` |
| `style-number` | The "Style Number" cell in **DESIGN & FIT**. `[]` while that section is closed. | `[{text:"Style Number:\nADAE000000",attributes:{}}]` |
| `color` | The color shown next to **COLOR**. Each color has its own product page. | `[{text:"Blue Multi",attributes:{}}]` |
| `fit` | The checked **FIT** button, such as "Standard". | `[{text:"Standard",attributes:{}}]` |
| `size` | The checked **SIZE** button. | `[{text:"4",attributes:{}}]` |

**The store checks a size before anyone chooses one.** In the captured page, the first size (`0`) was already checked when the page loaded. A `size` value doesn't show that someone picked it. Choose the size on the page before running the recipe.

## Brand, family and size

- **Brand.** `vendor` is how the store labels the product. The two pages we checked used different labels: "Adrianna by Adrianna Papell" with collection `adrianna-by-adrianna-papell`, and "Adrianna Papell" with collection `brand-adrianna-papell`. Report the label the page gives. Don't merge one into the other. In both pages, the store's structured data named the same brand as the vendor link. The page names no designer or collaboration, so the recipe returns neither.
- **Family.** `style-number` belongs to the style, not to one size. In the captured page, all 11 sizes had the same style number in the store's structured data. The style number, in lowercase, also ends the product page's address.
- **Size.** `size` is the label of the size button. The recipe doesn't return a size-level SKU, UPC, or variant ID (see below).

## What this recipe does not return

The store includes these values in the page, but Browser Recipes can't read where they sit:

- **Per-size barcode (UPC).** The page has a distinct 12-digit `barcode` for each size, but only inside page scripts. Browser Recipes reads only rendered elements.
- **Shopify variant ID.** Each size button carries `data-variant-id`. The runtime reads only a fixed set of attributes, and `data-variant-id` isn't one of them.
- **Structured data.** The page's JSON-LD (`ProductGroup` with brand, `productGroupID`, and one `Product` per size) and its meta tags are in `<script>` and `<meta>` elements. The runtime can't read either.
- **Price.** The page renders both a regular-price block and a sale-price block. The store's external stylesheet, which the captures don't include, decides which one shows. The recipe leaves price out rather than risk reporting the wrong one.
- **Source URL.** A run result contains only the outputs above. Use the URL of the tab you ran it in.

`enrichment.py` already looks up sizes and barcodes from the store's public product JSON for a printed style number. That is a separate path from this recipe.

Pages that don't have these elements return `[]`. A "virtual parent" page (one product with no color or size buttons and no style table) returns only `title` and `vendor`.

## Failures

- A page without the visible product name fails at the first step with `TARGET_UNAVAILABLE`. The store's "Verifying your connection" check is one such page.
- A tab outside `/products/` fails with `PATH_NOT_ALLOWED`.
- Grant `https://www.adriannapapell.com` to Browser Recipes in its settings.

## Verification

On November 29, 2026, plain HTTP requests to adriannapapell.com, including `robots.txt`, got a Cloudflare challenge (HTTP 403). A second fetcher got HTTP 429. The selectors therefore come from two public Internet Archive captures of the official store, fetched as the original markup:

- a color product page, captured March 2026
- a virtual-parent product page, captured October 2026

[`verify-runtime.mjs`](../../verify-runtime.mjs) ran the recipe through Browser Recipes' `executeDom` and `validateBundle`, in jsdom, on [synthetic copies](../../fixtures/) of those pages. It covered five cases:

- the page as served
- **DESIGN & FIT** open with size 4 chosen through the store's size label
- the virtual parent
- the bot check (`TARGET_UNAVAILABLE`)
- a collection page (`PATH_NOT_ALLOWED`)

All five passed on runtime commits `ffb4caa` (the store build, the same DOM and schema code as `aef8dab`, which the Claude extension pins) and `30e92b2`. Running the same cases on the two real captures, kept outside git, returned the same structure. Only the product name and style number differed from the placeholders.

The recipe has not run through the extension on a live tab. The Browser Recipes bridge listed no tabs and no Adrianna Papell grant. Two things can only be confirmed live:

- whether the store's scripts open **DESIGN & FIT** on load
- whether the size buttons render as visible elements
