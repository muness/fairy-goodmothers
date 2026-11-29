# Optional retailer recipes

These Browser Recipes definitions read a product page that is already open in the browser. Use them to look up a dress after reading its tag. They're optional. Album intake doesn't need them: the Claude extension and the album recipes that ship with Browser Recipes work without installing anything from this folder.

| Store | Recipe | What it returns |
| --- | --- | --- |
| Adrianna Papell | [Read product metadata](adapters/adrianna-papell/) | Product name, the store's vendor label, style number, selected color, fit and size |
| Azazie | [Read product metadata](adapters/azazie/) | Product heading, label stickers, selected color, Classic or Pleated option and size, plus the try-on and reviews links |

Both recipes only read the page. They don't click, choose options, or add to a cart. Each one runs only on its store's `/products/` pages. Each adapter's README lists what the store shows that the recipe can't return.

## Install

1. In Browser Recipes, open **Settings**, then **Installed library**.
2. Choose [`catalog.json`](catalog.json) from this folder. Review the changes, then click **Install changes**. The import adds or updates these two adapters and keeps everything else you've installed, including the album recipes.
3. Grant the store you'll use: `https://www.adriannapapell.com`, `https://www.azazie.com`, or both. A store you don't grant stays installed but can't run.

## Use

Open the product page and choose the size you want reported. For Adrianna Papell, open **DESIGN & FIT** too. Then run **Read product metadata** from the Browser Recipes runner. You can also run it from a terminal with the tab ID from `browser-recipes tabs`:

```sh
browser-recipes run '{"tabId":123,"adapterId":"adrianna-papell","recipeId":"read-product-metadata","inputs":{}}'
browser-recipes run '{"tabId":123,"adapterId":"azazie","recipeId":"read-product-metadata","inputs":{}}'
```

## Change a recipe

Edit the files under `adapters/`, then rebuild the bundle and test:

```sh
python3 recipes/pack.py > recipes/catalog.json
python3 -m unittest tests.test_retailer_recipes
```

The unit test checks that `catalog.json` matches the sources and that every recipe only reads. To also run the recipe steps through Browser Recipes' own validator and page code on the [synthetic fixtures](fixtures/), point it at a `browser-recipes` checkout and a `jsdom` package:

```sh
BROWSER_RECIPES_RUNTIME=../browser-recipes JSDOM_DIR=path/to/node_modules/jsdom \
  python3 -m unittest tests.test_retailer_recipes
```

Keep fixtures synthetic. Don't commit captured store pages, tag photos, or inventory rows.
