"""Offline tests for enrichment.py.

Every page here is synthetic: invented style names, colors, IDs and prices,
served by a fake fetcher. Nothing touches the network.
"""
import contextlib
import io
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import enrichment  # noqa: E402
from enrichment import COLUMNS, Response, enrich_items  # noqa: E402

US = "https://www.azazie.com"
CA = "https://www.azazie.ca"


# --------------------------------------------------------------------------
# Synthetic page builders
# --------------------------------------------------------------------------

def product_state(style="Zephyra", color_key="moss_mist", color_name="Moss Mist", family=900001,
                  variants=None, sizes=("2", "4", "6", "8"), list_price=150, shop_price=120,
                  currency="USD", brand_credit="", clearance=False):
    variants = variants or {"moss_mist": ("Moss Mist", 990001), "ink": ("Ink", 990002)}
    variant_id = variants[color_key][1]
    slug = f"{style.lower()}-{color_key.replace('_', '-')}-test-gown"
    details = (
        "An invented test gown.\n<br>\n<br>• Test Satin\n<br>• Hidden pockets\n"
        f"<br>• Style: {family}\n<br>• Model is 5'9\" wearing size 4\n<br>• Padding: Yes"
    )
    data = {
        "params": {"goodsId": family, "dressType": "dress"},
        "show404": False,
        "seoInfo": {"ogImage": "https://cdn.example.test/img/zephyra.jpg"},
        "detailsInfo": {"trackShowDetails": [
            {"key": "silhouette", "name": "Silhouette", "attr_value": "A-Line",
             "shown_value": "<span class=\"attr_name_strong\">Silhouette :</span> A-Line"},
            {"key": "fabric", "name": "Fabric", "attr_value": "Test Satin",
             "shown_value": "<span>Fabric :</span> Test Satin <div class=\"tip\">\n   Tooltip text that must not leak\n</div>"},
            {"key": "sleeves", "name": "Sleeves", "attr_value": "Sleeveless",
             "shown_value": "<span>Sleeves :</span> Sleeveless, Halter"},
            {"key": "shopByOccasion", "name": "Shop by Occasion", "attr_value": "Prom",
             "shown_value": "<span>Shop by Occasion :</span> Prom, Gala"},
        ]},
        "dataLayerInfo": {"pinterest_tag_event_detail": {"line_items": [
            {"product_id": f"TESTfeed{family}c{77}"}]}},
    }
    base = {
        "goodsId": family, "goodsStyleId": variant_id, "colorId": 77, "goodsName": f"{style} {color_name} Test Gown",
        "originGoodsName": style + " {color} Test Gown", "shownColor": color_name, "color": color_key,
        "catName": "Test Dresses", "noDealPrice": list_price, "shopPrice": shop_price, "onSaleTime": 1700000000,
        "brand": "", "brandInfo": {"name": brand_credit, "desc": ""}, "onlyHasClearance": clearance,
        "isDelete": 0, "isDisplay": 1, "goodsSn": "SN0000000000001",
        "goodsStyleIdInfo": {k: {"goodsStyleId": v[1]} for k, v in variants.items()},
        "goodsDetails": details,
    }
    style_info = {
        "color": {k: {"name": v[0], "key": k} for k, v in variants.items()},
        "size": [{"name": s, "key": s} for s in sizes],
        "sizeChart": {
            "inch": [{"name": s, "sizeDetail": [{"name": "Bust", "value": str(30 + i)},
                                                {"name": "Waist", "value": str(24 + i)}]} for i, s in enumerate(sizes)],
            "cm": [{"name": s, "sizeDetail": [{"name": "Bust", "value": str(76 + 2 * i)}]} for i, s in enumerate(sizes)],
        },
    }
    state = {"currencyCode": "__CUR__", "product": {"baseInfo": base, "styleInfo": style_info}}
    url_path = f"/products/{slug}/{variant_id}"
    return data, state, url_path


def nuxt_html(data, state, currency="USD", brand="Azazie", family=None):
    """Render a page whose state is a Nuxt-style IIFE with parameters and assignments."""
    body = json.dumps({"data": [data], "state": state}, ensure_ascii=True)
    body = body.replace('"__CUR__"', "a")
    js = (f"window.__NUXT__=(function(a,b,c,d){{c.note=\"set by assignment\";d[1]=!0;"
          f"return {body[:-1]},\"extra\":c,\"flags\":d,\"missing\":void 0,\"pad\":Array(2)}}"
          f"}}(\"{currency}\",null,{{}},[]));")
    sku = family if family is not None else (state.get("product", {}).get("baseInfo", {}).get("goodsId", ""))
    micro = (
        '<div class="product-microdata"><div typeof="schema:Product">'
        f'<div content="{sku}" property="schema:sku"></div>'
        f'<div content="TESTmpn{sku}" property="schema:mpn"></div>'
        f'<div rel="schema:Brand"><div typeof="schema:Thing"><div property="schema:name" content="{brand}"></div></div></div>'
        '<div property="schema:availability" content="http://schema.org/InStock"></div>'
        '</div></div>'
    )
    return f"<html><head></head><body>{micro}<script>{js}</script></body></html>"


def not_found_html(family):
    js = ("window.__NUXT__={data:[{params:{goodsId:%d,dressOnSale:0},show404:!0}],"
          "state:{product:{baseInfo:{}}}};" % family)
    return f"<html><body><script>{js}</script></body></html>"


def search_html(entries):
    state = {"list": {"prodList": entries}}
    return "<html><body><script>window.__NUXT__=" + json.dumps({"data": [{}], "state": state}) + ";</script></body></html>"


class FakeWeb:
    """Serves canned responses and records every URL requested."""

    def __init__(self, routes=None):
        self.routes = dict(routes or {})
        self.requested = []

    def page(self, url, body, status=200):
        self.routes[url] = Response(url, status, {}, body)

    def redirect(self, url, to, status=301):
        self.routes[url] = Response(url, status, {"Location": to}, "")

    def __call__(self, url, timeout=None):
        self.requested.append(url)
        r = self.routes.get(url)
        if isinstance(r, Exception):
            raise r
        return r if r is not None else Response(url, 404, {}, "<html>not here</html>")


def row(**kw):
    base = {"inventory_number": "T-001", "style": "ZEPHYRA", "tagged_color": "MOSS MIST", "us_size": "6",
            "retail_id": "555001", "code128_value": "AZ00000001", "tag_qr_url": "",
            "donation_batch": "test-batch", "review_note": "keep me", "photo_position": "3"}
    base.update(kw)
    return base


def serve_product(web, store=US, **kw):
    data, state, path = product_state(**kw)
    web.page(store + path, nuxt_html(data, state, currency=kw.get("currency", "USD")))
    return store + path


# --------------------------------------------------------------------------
# Tests
# --------------------------------------------------------------------------

class ContractTests(unittest.TestCase):
    def test_preserves_input_and_adds_string_columns_in_order(self):
        web = FakeWeb()
        items = [row(inventory_number="T-1"), row(inventory_number="T-2", style="", tagged_color="", code128_value=""),
                 {"inventory_number": "T-3", "brand": "from caller", "extra": "x"}]
        snapshot = json.loads(json.dumps(items))
        out = enrich_items(items, fetcher=web)
        self.assertEqual(len(out), 3)
        self.assertEqual(items, snapshot, "input list must not be mutated")
        for src, res in zip(items, out):
            self.assertEqual(list(res)[:len(src)], list(src))
            for k, v in src.items():
                self.assertEqual(res[k], v)
            added = [k for k in res if k not in src]
            self.assertEqual(added, [c for c in COLUMNS if c not in src])
            self.assertTrue(all(isinstance(res[c], str) for c in added))
        self.assertEqual(out[2]["brand"], "from caller", "existing columns are never overwritten")

    def test_empty_input(self):
        self.assertEqual(enrich_items([], fetcher=FakeWeb()), [])

    def test_rejects_non_list(self):
        with self.assertRaises(TypeError):
            enrich_items({"a": 1}, fetcher=FakeWeb())

    def test_writes_nothing_to_stdout(self):
        web = FakeWeb()
        web.routes["https://sl.azazie.com/boom"] = RuntimeError("socket exploded")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(io.StringIO()):
            enrich_items([row(tag_qr_url="https://sl.azazie.com/boom")], fetcher=web)
        self.assertEqual(buf.getvalue(), "")


class TagQrTests(unittest.TestCase):
    def setUp(self):
        self.web = FakeWeb()
        self.url = serve_product(self.web)
        self.web.redirect("https://sl.azazie.com/t3st01", self.url)

    def test_verified_match_fills_catalog_fields(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01")], fetcher=self.web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_match_basis"], "tag_qr")
        self.assertEqual(r["enrichment_confidence"], "verified")
        self.assertEqual((r["tag_style_check"], r["tag_color_check"], r["tag_size_check"]), ("match", "match", "offered"))
        self.assertEqual(r["retailer"], "Azazie")
        self.assertEqual((r["brand"], r["brand_status"]), ("Azazie", "verified"))
        self.assertEqual((r["designer"], r["designer_status"]), ("", "not_credited_on_page"))
        self.assertEqual(r["catalog_style_name"], "Zephyra")
        self.assertEqual(r["catalog_color"], "Moss Mist")
        self.assertEqual(r["catalog_family_id"], "900001")
        self.assertEqual(r["catalog_family_sku"], "900001")
        self.assertEqual(r["catalog_mpn"], "TESTmpn900001")
        self.assertEqual(r["catalog_variant_id"], "990001")
        self.assertEqual(r["catalog_color_id"], "77")
        self.assertEqual(r["catalog_feed_item_id"], "TESTfeed900001c77")
        self.assertEqual((r["exact_variant_sku"], r["exact_variant_sku_status"]), ("", "not_published"))
        self.assertEqual(r["gtin"], "")
        self.assertEqual(r["list_price"], "USD 150")
        self.assertEqual(r["current_price"], "USD 120")
        self.assertEqual(r["price_currency"], "USD")
        self.assertEqual(r["catalog_on_sale_date"], "2023-11-14")
        self.assertIn("InStock", r["catalog_availability"])
        self.assertEqual(r["catalog_sizes_offered"], "2 4 6 8")
        self.assertEqual(r["silhouette"], "A-Line")
        self.assertEqual(r["fabric"], "Test Satin")
        self.assertEqual(r["sleeves"], "Sleeveless, Halter")
        self.assertEqual(r["occasions"], "Prom, Gala")
        self.assertNotIn("Tooltip", r["catalog_attributes"])
        self.assertEqual(r["construction_details"], "Test Satin; Hidden pockets")
        self.assertEqual(r["padding"], "Yes")
        self.assertIn("wearing size 4", r["model_info"])
        self.assertTrue(r["size_chart_tag_size_in"].startswith("bust 32 / waist 26"))
        self.assertTrue(r["size_chart_tag_size_cm"].startswith("bust 80"))
        self.assertEqual(r["catalog_image_url"], "https://cdn.example.test/img/zephyra.jpg")
        self.assertEqual(r["retailer_product_url"], self.url)
        self.assertEqual(r["retailer_source_urls"], "https://sl.azazie.com/t3st01 | " + self.url)
        self.assertEqual(r["tag_barcode_type"], "retailer unit code ('AZ' prefix, Azazie tag format); not a GTIN")
        self.assertEqual(r["tag_codes_on_retailer_page"], "retail_id not found; code128_value not found (checked locally)")
        self.assertIn("unit-level tag codes", r["identifier_note"])

    def test_color_contradiction_is_conflict_and_attaches_nothing(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", tagged_color="INK")], fetcher=self.web)[0]
        self.assertEqual(r["enrichment_status"], "conflict")
        self.assertEqual(r["tag_color_check"], "mismatch")
        for c in ("brand", "catalog_family_id", "catalog_variant_id", "catalog_product_name", "list_price", "fabric"):
            self.assertEqual(r[c], "", c)
        self.assertIn("contradicts the tag", r["enrichment_note"])
        self.assertIn("'INK'", r["enrichment_note"])

    def test_style_contradiction_is_conflict_and_does_not_search(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", style="ORLAVEN")], fetcher=self.web)[0]
        self.assertEqual(r["enrichment_status"], "conflict")
        self.assertFalse(any("/search" in u for u in self.web.requested))

    def test_blank_tag_text_is_probable_not_verified(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", style="", tagged_color="")], fetcher=self.web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_confidence"], "probable")
        self.assertEqual(r["tag_style_check"], "not_on_tag")
        self.assertEqual(r["brand_status"], "probable")

    def test_size_not_offered_is_noted(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", us_size="26W")], fetcher=self.web)[0]
        self.assertEqual(r["tag_size_check"], "not_offered")
        self.assertIn("not in the retailer's size list", r["enrichment_note"])
        self.assertEqual(r["size_chart_tag_size_in"], "")

    def test_designer_credit_is_kept_apart_from_brand(self):
        web = FakeWeb()
        url = serve_product(web, brand_credit="Invented Atelier Credit")
        web.redirect("https://sl.azazie.com/d3s1gn", url)
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/d3s1gn")], fetcher=web)[0]
        self.assertEqual(r["brand"], "Azazie")
        self.assertEqual((r["designer"], r["designer_status"]), ("Invented Atelier Credit", "credited"))

    def test_tag_code_found_on_page_is_reported(self):
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", retail_id="900001")], fetcher=self.web)[0]
        self.assertIn("retail_id found", r["tag_codes_on_retailer_page"])


class StorefrontFallbackTests(unittest.TestCase):
    def test_reads_other_storefront_when_us_page_is_gone(self):
        web = FakeWeb()
        data, state, path = product_state(currency="CAD", list_price=210, shop_price=35, clearance=True)
        web.page(US + path, not_found_html(900001), status=404)
        web.page(CA + path, nuxt_html(data, state, currency="CAD"))
        web.redirect("https://sl.azazie.com/cl34r1", US + path)
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/cl34r1")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_confidence"], "verified")
        self.assertEqual(r["retailer_storefront"], "azazie.ca")
        self.assertEqual(r["list_price"], "CAD 210")
        self.assertEqual(r["current_price"], "CAD 35")
        self.assertIn("clearance only", r["catalog_availability"])
        self.assertIn("page not found", r["enrichment_note"])
        self.assertIn("azazie.ca", r["enrichment_note"])

    def test_page_unavailable_everywhere_keeps_link_level_ids(self):
        web = FakeWeb()
        path = "/products/zephyra-moss-mist-test-gown/990001"
        web.page(US + path, not_found_html(900001), status=404)
        web.page(CA + path, not_found_html(900001), status=404)
        web.redirect("https://sl.azazie.com/g0n3", US + path)
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/g0n3")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "page_unavailable")
        self.assertEqual(r["catalog_variant_id"], "990001")
        self.assertEqual(r["catalog_family_id"], "900001")
        self.assertEqual((r["tag_style_check"], r["tag_color_check"]), ("match", "match"))
        self.assertEqual((r["brand"], r["brand_status"]), ("Azazie", "probable"))
        self.assertEqual(r["list_price"], "")

    def test_unavailable_page_whose_url_contradicts_tag_is_conflict(self):
        web = FakeWeb()
        path = "/products/orlaven-ink-test-gown/990009"
        web.page(US + path, not_found_html(900009), status=404)
        web.redirect("https://sl.azazie.com/x0x0", US + path)
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/x0x0")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "conflict")
        self.assertEqual(r["brand"], "")


class SearchTests(unittest.TestCase):
    def entry(self, family, name, path):
        return {"goodsId": family, "goodsName": name, "goodsUrl": path + "?sourceTag=x"}

    def test_search_by_style_when_row_barcode_has_retailer_format(self):
        web = FakeWeb()
        data, state, ink_path = product_state(color_key="ink", color_name="Ink")
        web.page(US + ink_path, nuxt_html(data, state))
        moss = serve_product(web)
        web.page(US + "/search?q=ZEPHYRA", search_html([self.entry(900001, "Zephyra Ink Test Gown", ink_path),
                                                         self.entry(900777, "Zephyrance Gold Gown", "/products/zephyrance/1")]))
        web.redirect(US + "/products/x/990001", moss)
        r = enrich_items([row()], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_match_basis"], "official_search")
        self.assertEqual(r["enrichment_confidence"], "probable")
        self.assertEqual(r["catalog_variant_id"], "990001")
        self.assertEqual(r["catalog_color"], "Moss Mist")
        self.assertEqual((r["brand"], r["brand_status"]), ("Azazie", "probable"))
        self.assertIn("'AZ' prefix", r["enrichment_note"])
        self.assertNotIn(US + "/products/zephyrance/1", web.requested, "a different style name is not a match")

    def test_two_families_with_style_and_color_is_ambiguous(self):
        web = FakeWeb()
        a = product_state(family=900001)
        b = product_state(family=900002, variants={"moss_mist": ("Moss Mist", 990101)})
        web.page(US + a[2], nuxt_html(a[0], a[1]))
        web.page(US + b[2], nuxt_html(b[0], b[1]))
        web.page(US + "/search?q=ZEPHYRA", search_html([self.entry(900001, "Zephyra Moss Mist Test Gown", a[2]),
                                                         self.entry(900002, "Zephyra Moss Mist Test Gown", b[2])]))
        r = enrich_items([row()], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "ambiguous")
        self.assertEqual(r["catalog_variant_id"], "")
        self.assertEqual(r["brand"], "")

    def test_style_found_but_color_not_offered(self):
        web = FakeWeb()
        data, state, path = product_state()
        web.page(US + path, nuxt_html(data, state))
        web.page(US + "/search?q=ZEPHYRA", search_html([self.entry(900001, "Zephyra Moss Mist Test Gown", path)]))
        r = enrich_items([row(tagged_color="SAFFRON")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "not_found")
        self.assertIn("not in color 'SAFFRON'", r["enrichment_note"])
        self.assertEqual(r["catalog_family_id"], "")

    def test_no_search_without_row_level_retailer_evidence(self):
        web = FakeWeb()
        items = [row(code128_value="012345678905"), row(code128_value="X9-445"), row(code128_value="")]
        out = enrich_items(items, fetcher=web)
        self.assertEqual(web.requested, [], "other rows' brand must not trigger a search")
        for r in out:
            self.assertEqual(r["enrichment_status"], "not_found")
            self.assertEqual(r["brand"], "")
            self.assertEqual(r["brand_status"], "not_observed")
        self.assertEqual(out[0]["gtin"], "012345678905")
        self.assertEqual(out[0]["gtin_source"], "tag barcode (valid GS1 check digit)")
        self.assertEqual(out[0]["tag_barcode_type"], "GTIN (UPC-A, check digit valid)")

    def test_retailer_hint_allows_search(self):
        web = FakeWeb()
        web.page(US + "/search?q=ZEPHYRA", search_html([]))
        r = enrich_items([row(code128_value="", retailer_hint="Azazie")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "not_found")
        self.assertIn("row names Azazie", r["enrichment_note"])
        self.assertEqual(web.requested, [US + "/search?q=ZEPHYRA"])


class ProductUrlTests(unittest.TestCase):
    def test_supplied_url_for_other_color_switches_to_tagged_variant(self):
        web = FakeWeb()
        data, state, ink_path = product_state(color_key="ink", color_name="Ink")
        web.page(US + ink_path, nuxt_html(data, state))
        moss = serve_product(web)
        web.redirect(US + "/products/x/990001", moss)
        r = enrich_items([row(code128_value="", product_url=US + ink_path)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_match_basis"], "product_url")
        self.assertEqual(r["enrichment_confidence"], "probable")
        self.assertEqual(r["catalog_variant_id"], "990001")
        self.assertIn("switched to the tagged color", r["enrichment_note"])

    def test_contradicting_url_falls_back_to_search_when_row_allows(self):
        web = FakeWeb()
        other = serve_product(web, style="Orlaven", family=900050,
                              variants={"moss_mist": ("Moss Mist", 990050)})
        moss = serve_product(web)
        web.page(US + "/search?q=ZEPHYRA", search_html([{"goodsId": 900001, "goodsName": "Zephyra Moss Mist Test Gown",
                                                          "goodsUrl": moss[len(US):]}]))
        r = enrich_items([row(product_url=other)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["enrichment_match_basis"], "official_search")
        self.assertIn("contradicts the tag", r["enrichment_note"])

    def test_contradicting_url_without_search_is_conflict(self):
        web = FakeWeb()
        other = serve_product(web, style="Orlaven", family=900050, variants={"moss_mist": ("Moss Mist", 990050)})
        r = enrich_items([row(code128_value="", product_url=other)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "conflict")

    def test_url_without_printed_style_is_not_attached(self):
        web = FakeWeb()
        url = serve_product(web)
        r = enrich_items([row(style="", code128_value="", product_url=url)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "not_found")
        self.assertEqual(r["catalog_family_id"], "")

    def test_qr_wins_over_disagreeing_product_url(self):
        web = FakeWeb()
        moss = serve_product(web)
        data, state, ink_path = product_state(color_key="ink", color_name="Ink")
        web.page(US + ink_path, nuxt_html(data, state))
        web.redirect("https://sl.azazie.com/t3st01", moss)
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01", product_url=US + ink_path)], fetcher=web)[0]
        self.assertEqual(r["catalog_variant_id"], "990001")
        self.assertIn("different variant than the tag QR", r["enrichment_note"])

    def test_generic_retailer_json_ld(self):
        web = FakeWeb()
        url = "https://shop.example-gowns.test/p/zephyra-moss-mist"
        ld = {"@context": "https://schema.org", "@type": "Product", "name": "Zephyra Gown",
              "brand": {"@type": "Brand", "name": "Invented Label"}, "color": "Moss Mist", "sku": "IL-ZEP-01",
              "mpn": "ZEP01", "gtin13": "4006381333931", "material": "Test Crepe",
              "offers": {"@type": "Offer", "price": "180.00", "priceCurrency": "USD",
                         "availability": "https://schema.org/InStock"}}
        page = ('<html><head><meta property="og:site_name" content="Example Gowns">'
                f'<script type="application/ld+json">{json.dumps(ld)}</script></head></html>')
        web.page(url, page)
        r = enrich_items([row(code128_value="", product_url=url)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["retailer"], "Example Gowns")
        self.assertEqual((r["brand"], r["brand_status"]), ("Invented Label", "probable"))
        self.assertEqual(r["designer_status"], "not_checked")
        self.assertEqual(r["catalog_family_sku"], "IL-ZEP-01")
        self.assertEqual(r["gtin"], "4006381333931")
        self.assertEqual(r["gtin_source"], "retailer page")
        self.assertEqual(r["list_price"], "USD 180")
        self.assertEqual(r["fabric"], "Test Crepe")
        self.assertEqual(r["tag_color_check"], "match")


class SafetyTests(unittest.TestCase):
    def test_photo_and_private_links_are_never_fetched(self):
        web = FakeWeb()
        items = [row(code128_value="", product_url="https://photos.google.com/share/AAA/photo/BBB"),
                 row(code128_value="", tag_qr_url="https://lh3.googleusercontent.com/abc"),
                 row(code128_value="", product_url="http://192.168.1.10/p"),
                 row(code128_value="", product_url="https://localhost/p"),
                 row(code128_value="", product_url="https://user:pw@shop.example.test/p"),
                 row(code128_value="", product_url="file:///etc/passwd")]
        out = enrich_items(items, fetcher=web)
        self.assertEqual(web.requested, [])
        self.assertTrue(all(r["enrichment_status"] == "unsupported" for r in out))

    def test_redirect_off_retailer_site_is_refused(self):
        web = FakeWeb()
        web.redirect("https://sl.azazie.com/ev1l", "https://tracker.example.test/collect")
        r = enrich_items([row(code128_value="", tag_qr_url="https://sl.azazie.com/ev1l")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "error")
        self.assertIn("left the retailer's sites", r["enrichment_note"])
        self.assertEqual(web.requested, ["https://sl.azazie.com/ev1l"])

    def test_redirect_loop_is_bounded(self):
        web = FakeWeb()
        web.redirect("https://sl.azazie.com/l00p", "https://sl.azazie.com/l00p")
        r = enrich_items([row(code128_value="", tag_qr_url="https://sl.azazie.com/l00p")], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "error")

    def test_only_public_links_and_style_names_leave_the_machine(self):
        web = FakeWeb()
        url = serve_product(web)
        web.redirect("https://sl.azazie.com/t3st01", url)
        web.page(US + "/search?q=ZEPHYRA", search_html([]))
        items = [row(inventory_number="INV-SECRET-1", retail_id="777123", code128_value="AZ99887766",
                     tag_qr_url="https://sl.azazie.com/t3st01",
                     tag_photo_url="https://photos.google.com/share/ALBUM/photo/P1"),
                 row(inventory_number="INV-SECRET-2", retail_id="777124", code128_value="AZ99887767")]
        enrich_items(items, fetcher=web)
        sent = " ".join(web.requested)
        for secret in ("INV-SECRET", "777123", "777124", "AZ99887766", "AZ99887767", "photos.google", "ALBUM"):
            self.assertNotIn(secret, sent)

    def test_network_failure_is_reported_per_row(self):
        web = FakeWeb()
        web.routes["https://sl.azazie.com/d0wn"] = enrichment.FetchError("network error: timed out")
        url = serve_product(web)
        web.redirect("https://sl.azazie.com/t3st01", url)
        out = enrich_items([row(code128_value="", tag_qr_url="https://sl.azazie.com/d0wn"),
                            row(tag_qr_url="https://sl.azazie.com/t3st01")], fetcher=web)
        self.assertEqual(out[0]["enrichment_status"], "error")
        self.assertIn("timed out", out[0]["enrichment_note"])
        self.assertEqual(out[1]["enrichment_status"], "matched")

    def test_exhausted_budget_makes_no_requests(self):
        web = FakeWeb()
        r = enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01")], fetcher=web, budget_seconds=0)[0]
        self.assertEqual(r["enrichment_status"], "error")
        self.assertIn("budget", r["enrichment_note"])
        self.assertEqual(web.requested, [])

    def test_same_url_is_fetched_once_per_batch(self):
        web = FakeWeb()
        url = serve_product(web)
        web.redirect("https://sl.azazie.com/t3st01", url)
        enrich_items([row(tag_qr_url="https://sl.azazie.com/t3st01") for _ in range(5)], fetcher=web)
        self.assertEqual(web.requested.count(url), 1)

    def test_url_refusal(self):
        ok = ["https://www.azazie.com/products/a/1", "http://sl.azazie.com/abc", "https://shop.example.test:443/x"]
        bad = ["https://photos.google.com/x", "https://photos.app.goo.gl/x", "https://10.0.0.1/", "https://[::1]/",
               "ftp://example.test/x", "https://example.test:8443/", "https://intranet/", "javascript:alert(1)"]
        for u in ok:
            self.assertEqual(enrichment.url_refusal(u), "", u)
        for u in bad:
            self.assertNotEqual(enrichment.url_refusal(u), "", u)

    def test_default_fetcher_refuses_non_public_dns(self):
        with self.assertRaises(enrichment.FetchError):
            enrichment._require_public_dns("localhost")


class BatchTests(unittest.TestCase):
    def test_batch_context_is_counted_per_batch_and_never_assigns_brand(self):
        web = FakeWeb()
        url = serve_product(web)
        web.redirect("https://sl.azazie.com/t3st01", url)
        items = [row(donation_batch="b1", tag_qr_url="https://sl.azazie.com/t3st01"),
                 row(donation_batch="b1", style="", tagged_color="", code128_value=""),
                 row(donation_batch="b2", code128_value="012345678905")]
        out = enrich_items(items, fetcher=web)
        self.assertIn("1 of 2 rows have a tag QR resolving to Azazie", out[1]["batch_brand_context"])
        self.assertIn("not evidence for any single row", out[1]["batch_brand_context"])
        self.assertEqual(out[1]["brand"], "")
        self.assertEqual(out[2]["batch_brand_context"], "b2: no tag QR resolved to a retailer")
        self.assertEqual(out[2]["brand"], "")


class ParserTests(unittest.TestCase):
    def test_nuxt_iife_with_assignments(self):
        page = ('<script>window.__NUXT__=(function(a,b,c,d){c.k="\\u002Fpath";c["q"]=b;d[2]=a;'
                'return {x:a,y:[b,!1,void 0,-3.5],"z w":c,arr:d,big:Array(2),s:\'it\\\'s\'}}'
                '(1,"two",{},[]));</script>')
        st = enrichment.parse_nuxt_state(page)
        self.assertEqual(st["x"], 1)
        self.assertEqual(st["y"], ["two", False, None, -3.5])
        self.assertEqual(st["z w"], {"k": "/path", "q": "two"})
        self.assertEqual(st["arr"], [None, None, 1])
        self.assertEqual(st["big"], [None, None])
        self.assertEqual(st["s"], "it's")

    def test_malformed_state_falls_back_to_static_metadata(self):
        web = FakeWeb()
        url = US + "/products/zephyra-moss-mist-test-gown/990001"
        page = ('<html><head><meta property="og:type" content="product">'
                '<meta property="og:title" content="Zephyra Moss Mist Test Gown">'
                '<meta property="product:price:amount" content="150"></head>'
                '<body><script>window.__NUXT__=(function(a){return {x:a+1}}(1));</script></body></html>')
        web.page(url, page)
        with contextlib.redirect_stderr(io.StringIO()):
            r = enrich_items([row(code128_value="", product_url=url)], fetcher=web)[0]
        self.assertEqual(r["enrichment_status"], "matched")
        self.assertEqual(r["retailer"], "Azazie")
        self.assertEqual(r["catalog_product_name"], "Zephyra Moss Mist Test Gown")
        self.assertEqual(r["list_price"], "150")
        self.assertEqual(r["catalog_family_id"], "", "no IDs are invented when the state can't be read")

    def test_classify_barcode(self):
        hints = (("AZ", "'AZ' prefix"),)
        self.assertEqual(enrichment.classify_barcode("4006381333931"), "GTIN (EAN-13, check digit valid)")
        self.assertEqual(enrichment.classify_barcode("4006381333932"), "numeric code (not a valid GTIN)")
        self.assertEqual(enrichment.classify_barcode("AZ123", hints), "retailer unit code ('AZ' prefix); not a GTIN")
        self.assertEqual(enrichment.classify_barcode("Q-77"), "alphanumeric code; not a GTIN")
        self.assertEqual(enrichment.classify_barcode(""), "")


if __name__ == "__main__":
    unittest.main()
