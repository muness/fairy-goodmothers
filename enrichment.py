"""Retailer enrichment for dress inventory rows.

``enrich_items(items)`` takes the rows a volunteer has already read from
tags (inventory_number, style, tagged_color, us_size, retail_id,
code128_value, tag_qr_url, and optionally product_url) and adds public
retailer catalog details: brand, catalog identifiers at the right level
(family vs color variant vs size), list price, garment attributes, and a
status and source for each conclusion.

Rules this module follows:

* Every input key and value is returned unchanged. New columns (all strings)
  are added in the fixed order of ``COLUMNS``. A column that already exists
  in the input is left alone.
* A catalog product is attached to a row only through that row's own
  evidence: its tag QR link, a product_url supplied for the row, or an
  official-site search for its printed style when the row's own barcode has
  the retailer's code format. A product whose style or color contradicts
  the tag is never attached. It is reported as a conflict instead.
  Evidence from other rows in the batch is reported as context only.
* Only public retailer URLs are fetched, over HTTPS, with bounded time,
  size, request count and redirects. Photo-hosting links are refused.
  Nothing from the row except the tag's own link, a supplied product link,
  or the printed style name is sent over the network. Inventory numbers and
  tag codes are compared with fetched pages locally.
* Page JavaScript is never executed. Azazie's server-rendered state is
  read by a small parser for JavaScript literals.
* Nothing is written to stdout. Per-row problems are reported in
  ``enrichment_status`` and ``enrichment_note``.

Standard library only. Python 3.9 or later.
"""

import html as html_lib
import ipaddress
import json
import re
import socket
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

__all__ = ["enrich_items", "COLUMNS", "HttpFetcher", "Response"]

# Output columns, in the order they are added to each row.
COLUMNS = [
    "enrichment_status",          # matched | conflict | ambiguous | not_found | page_unavailable | unsupported | skipped | error
    "enrichment_match_basis",     # tag_qr | product_url | official_search
    "enrichment_confidence",      # verified | probable | none
    "enrichment_note",
    "retailer",
    "retailer_storefront",
    "retailer_product_url",
    "retailer_source_urls",
    "retailer_fetched_at",
    "brand",
    "brand_status",               # verified | probable | not_observed
    "brand_basis",
    "designer",
    "designer_status",            # credited | not_credited_on_page | not_checked
    "batch_brand_context",
    "tag_style_check",            # match | mismatch | not_on_tag | not_checked
    "tag_color_check",
    "tag_size_check",             # offered | not_offered | not_on_tag | not_checked
    "catalog_product_name",
    "catalog_style_name",
    "catalog_color",
    "catalog_category",
    "catalog_family_id",
    "catalog_family_sku",
    "catalog_mpn",
    "catalog_variant_id",
    "catalog_color_id",
    "catalog_feed_item_id",
    "exact_variant_sku",
    "exact_variant_sku_status",
    "gtin",
    "gtin_source",
    "tag_barcode_type",
    "tag_codes_on_retailer_page",
    "identifier_note",
    "list_price",
    "current_price",
    "price_currency",
    "catalog_availability",
    "catalog_on_sale_date",
    "catalog_sizes_offered",
    "silhouette",
    "neckline",
    "sleeves",
    "length",
    "fabric",
    "features",
    "occasions",
    "catalog_attributes",
    "construction_details",
    "padding",
    "model_info",
    "size_chart_tag_size_in",
    "size_chart_tag_size_cm",
    "catalog_image_url",
]

USER_AGENT = "Mozilla/5.0 (compatible; dress-inventory-enrichment/1.0)"
MAX_BODY_BYTES = 6 * 1024 * 1024
MAX_REDIRECTS = 5
REQUEST_TIMEOUT = 20.0
DEFAULT_BUDGET_SECONDS = 150.0
MAX_SEARCH_FAMILIES = 3

# Hosts whose links can carry album or account data. Never fetched.
_PRIVATE_HOST_SUFFIXES = (
    "photos.google.com", "photos.app.goo.gl", "googleusercontent.com",
    "drive.google.com", "docs.google.com", "accounts.google.com",
    "icloud.com", "dropbox.com", "onedrive.live.com",
)


def _log(msg):
    print("enrichment: " + msg, file=sys.stderr)


# --------------------------------------------------------------------------
# HTTP
# --------------------------------------------------------------------------

class Response:
    """One HTTP response, without following redirects."""

    def __init__(self, url, status, headers=None, body=""):
        self.url = url
        self.status = status
        self.headers = {k.lower(): v for k, v in (headers or {}).items()}
        self.body = body

    @property
    def location(self):
        return self.headers.get("location", "")


class BudgetExceeded(Exception):
    pass


class FetchError(Exception):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class HttpFetcher:
    """Plain HTTPS GET with no cookies, no redirects, capped size, and a public-IP check."""

    def __init__(self, timeout=REQUEST_TIMEOUT, max_bytes=MAX_BODY_BYTES):
        self.timeout = timeout
        self.max_bytes = max_bytes
        self._opener = urllib.request.build_opener(_NoRedirect)

    def __call__(self, url, timeout=None):
        host = urllib.parse.urlsplit(url).hostname or ""
        _require_public_dns(host)
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml",
            "Accept-Language": "en-US,en;q=0.8",
        })
        try:
            resp = self._opener.open(req, timeout=timeout or self.timeout)
            status, headers, fp = resp.status, dict(resp.headers), resp
        except urllib.error.HTTPError as e:
            status, headers, fp = e.code, dict(e.headers or {}), e
        except (urllib.error.URLError, OSError) as e:
            raise FetchError(f"network error: {getattr(e, 'reason', e)}")
        try:
            raw = fp.read(self.max_bytes + 1) if fp is not None else b""
        except OSError as e:
            raise FetchError(f"read error: {e}")
        finally:
            try:
                fp.close()
            except Exception:
                pass
        if len(raw) > self.max_bytes:
            raise FetchError("response too large")
        return Response(url, status, headers, raw.decode("utf-8", "replace"))


def _require_public_dns(host):
    try:
        infos = socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)
    except OSError as e:
        raise FetchError(f"DNS lookup failed for {host}: {e}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if not ip.is_global:
            raise FetchError(f"{host} resolves to a non-public address")


def url_refusal(url):
    """Return why a URL must not be fetched, or '' if it is a public web URL."""
    try:
        parts = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return "not a valid URL"
    if parts.scheme not in ("https", "http"):
        return "not an http(s) URL"
    host = (parts.hostname or "").lower().rstrip(".")
    if not host or "." not in host:
        return "URL has no public host name"
    if parts.username or parts.password:
        return "URL carries credentials"
    try:
        port = parts.port
    except ValueError:
        return "URL has an invalid port"
    if port not in (None, 80, 443):
        return "URL uses a non-standard port"
    try:
        ipaddress.ip_address(host.strip("[]"))
        return "URL host is an IP address"
    except ValueError:
        pass
    if host == "localhost" or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
        return "URL host is not public"
    if any(host == s or host.endswith("." + s) for s in _PRIVATE_HOST_SUFFIXES):
        return "photo or account links are never fetched"
    return ""


def _https(url):
    parts = urllib.parse.urlsplit(url.strip())
    if parts.scheme == "http":
        parts = parts._replace(scheme="https", netloc=parts.netloc.replace(":80", ""))
    return urllib.parse.urlunsplit(parts)


class _Session:
    """Shared, thread-safe request accounting and caching for one batch."""

    def __init__(self, fetcher, budget_seconds, max_requests):
        self.fetcher = fetcher
        self.deadline = time.monotonic() + budget_seconds
        self.max_requests = max_requests
        self.requests = 0
        self._lock = threading.Lock()
        self._cache = {}

    def get(self, url):
        with self._lock:
            entry = self._cache.get(url)
            if entry is None:
                entry = {"event": threading.Event(), "value": None, "error": None}
                self._cache[url] = entry
                owner = True
            else:
                owner = False
        if not owner:
            entry["event"].wait(max(0.0, self.deadline - time.monotonic()) + 1)
            if entry["error"]:
                raise entry["error"]
            if entry["value"] is None:
                raise BudgetExceeded("time budget exhausted")
            return entry["value"]
        try:
            remaining = self.deadline - time.monotonic()
            with self._lock:
                if remaining <= 1 or self.requests >= self.max_requests:
                    raise BudgetExceeded("time or request budget exhausted")
                self.requests += 1
            try:
                entry["value"] = self.fetcher(url, timeout=min(REQUEST_TIMEOUT, remaining))
            except TypeError:
                entry["value"] = self.fetcher(url)
            return entry["value"]
        except (FetchError, BudgetExceeded) as e:
            entry["error"] = e
            raise
        except Exception as e:  # unexpected fetcher failure: report per row
            entry["error"] = FetchError(f"fetch failed: {e.__class__.__name__}: {e}")
            raise entry["error"]
        finally:
            entry["event"].set()

    def follow(self, url, allow_host):
        """GET url, following up to MAX_REDIRECTS redirects that stay on allowed hosts.

        Returns (final Response, [urls visited])."""
        chain = []
        current = url
        for _ in range(MAX_REDIRECTS + 1):
            why = url_refusal(current)
            if why:
                raise FetchError(f"refused {current}: {why}")
            host = urllib.parse.urlsplit(current).hostname.lower()
            if not allow_host(host):
                raise FetchError(f"redirect left the retailer's sites (to {host})")
            current = _https(current)
            chain.append(current)
            resp = self.get(current)
            if resp.status in (301, 302, 303, 307, 308) and resp.location:
                current = urllib.parse.urljoin(current, resp.location)
                continue
            return resp, chain
        raise FetchError("too many redirects")


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

def _s(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _norm(text):
    """Comparable form of a style or color name: lowercase words joined by '_'."""
    return "_".join(re.findall(r"[a-z0-9]+", (text or "").lower()))


def _strip_tags(text):
    text = re.sub(r"<br\s*/?>", "\n", text or "", flags=re.I)
    text = re.sub(r"<[^>]+>", "", text)
    return html_lib.unescape(text).strip()


def _size_key(size):
    s = (size or "").strip().upper()
    s = re.sub(r"^(US|SIZE)\s*", "", s)
    return s.replace(" ", "")


def _fmt_price(amount, currency):
    a = _s(amount)
    if not a:
        return ""
    try:
        a = f"{float(a):.2f}".rstrip("0").rstrip(".")
    except ValueError:
        pass
    return f"{currency} {a}".strip()


def _gtin_valid(digits):
    if not digits.isdigit() or len(digits) not in (8, 12, 13, 14):
        return False
    body, check = digits[:-1], int(digits[-1])
    total = sum(int(d) * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def classify_barcode(value, prefix_hints=()):
    """Describe a tag barcode value without attributing it to a retailer."""
    v = (value or "").strip()
    if not v:
        return ""
    if v.isdigit():
        if _gtin_valid(v):
            kind = {8: "EAN-8", 12: "UPC-A", 13: "EAN-13", 14: "GTIN-14"}[len(v)]
            return f"GTIN ({kind}, check digit valid)"
        return "numeric code (not a valid GTIN)"
    for prefix, label in prefix_hints:
        if v.upper().startswith(prefix):
            return f"retailer unit code ({label}); not a GTIN"
    return "alphanumeric code; not a GTIN"


def _code_on_page(code, page):
    if not code or not page:
        return None
    return re.search(r"(?<![A-Za-z0-9])" + re.escape(code) + r"(?![A-Za-z0-9])", page) is not None


# --------------------------------------------------------------------------
# JavaScript literal parser (for server-rendered Nuxt state). Never executes code.
# --------------------------------------------------------------------------

_JS_TOKEN = re.compile(r"""
 (?P<ws>\s+)
|(?P<num>(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?)
|(?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
|(?P<id>[A-Za-z_$][\w$]*)
|(?P<p>[{}\[\]():,;.=!\-+])
""", re.X | re.S)

_JS_ESC = {"n": "\n", "t": "\t", "r": "\r", "b": "\b", "f": "\f", "v": "\v", "0": "\0"}


def _js_unquote(lit):
    body, out, i = lit[1:-1], [], 0
    while i < len(body):
        c = body[i]
        if c != "\\":
            out.append(c)
            i += 1
            continue
        n = body[i + 1] if i + 1 < len(body) else ""
        if n == "u" and body[i + 2:i + 3] == "{":
            j = body.index("}", i)
            out.append(chr(int(body[i + 3:j], 16)))
            i = j + 1
        elif n == "u":
            out.append(chr(int(body[i + 2:i + 6], 16)))
            i += 6
        elif n == "x":
            out.append(chr(int(body[i + 2:i + 4], 16)))
            i += 4
        else:
            out.append(_JS_ESC.get(n, n))
            i += 2
    s = "".join(out)
    try:
        return s.encode("utf-16", "surrogatepass").decode("utf-16")
    except UnicodeError:
        return s


class _JsParser:
    MAX_TOKENS = 3_000_000

    def __init__(self, src):
        self.toks = []
        pos, n = 0, len(src)
        while pos < n:
            m = _JS_TOKEN.match(src, pos)
            if not m:
                raise ValueError(f"unexpected character at {pos}")
            pos = m.end()
            if m.lastgroup != "ws":
                self.toks.append((m.lastgroup, m.group()))
                if len(self.toks) > self.MAX_TOKENS:
                    raise ValueError("state too large")
        self.i = 0
        self.env = {}

    def peek(self):
        return self.toks[self.i] if self.i < len(self.toks) else (None, None)

    def take(self, val=None):
        if self.i >= len(self.toks):
            raise ValueError("unexpected end of state")
        t = self.toks[self.i]
        if val is not None and t[1] != val:
            raise ValueError(f"expected {val!r}, got {t[1]!r}")
        self.i += 1
        return t

    def _comma(self):
        if self.peek()[1] == ",":
            self.take(",")

    def expr(self, depth=0):
        if depth > 200:
            raise ValueError("state nested too deeply")
        kind, v = self.peek()
        if v == "{":
            self.take("{")
            obj = {}
            while self.peek()[1] != "}":
                k_kind, k = self.take()
                key = _js_unquote(k) if k_kind == "str" else k
                self.take(":")
                obj[key] = self.expr(depth + 1)
                self._comma()
            self.take("}")
            return obj
        if v == "[":
            self.take("[")
            arr = []
            while self.peek()[1] != "]":
                arr.append(self.expr(depth + 1))
                self._comma()
            self.take("]")
            return arr
        if v == "!":
            self.take("!")
            return not self.expr(depth + 1)
        if v == "-":
            self.take("-")
            val = self.expr(depth + 1)
            return -val if isinstance(val, (int, float)) else None
        if kind == "str":
            self.take()
            return _js_unquote(v)
        if kind == "num":
            self.take()
            f = float(v)
            return int(f) if re.fullmatch(r"\d+", v) else f
        if kind == "id":
            self.take()
            if v == "true":
                return True
            if v == "false":
                return False
            if v in ("null", "undefined"):
                return None
            if v == "void":
                self.expr(depth + 1)
                return None
            if v == "Array" and self.peek()[1] == "(":
                self.take("(")
                count = self.expr(depth + 1)
                self.take(")")
                return [None] * min(int(count or 0), 10000)
            return self.env.get(v)
        raise ValueError(f"unsupported token {v!r}")


def parse_nuxt_state(page):
    """Parse ``window.__NUXT__=(function(...){...; return {...}}(...))`` or ``window.__NUXT__={...}``."""
    start = page.find("window.__NUXT__")
    if start < 0:
        return None
    end = page.find("</script>", start)
    src = page[start:end if end > 0 else len(page)].strip().rstrip(";")
    p = _JsParser(src)
    for t in ("window", ".", "__NUXT__", "="):
        p.take(t)
    if p.peek()[1] == "{":
        return p.expr()
    p.take("(")
    p.take("function")
    p.take("(")
    params = []
    while p.peek()[1] != ")":
        params.append(p.take()[1])
        p._comma()
    p.take(")")
    p.take("{")
    body_start, depth = p.i, 1
    while depth:
        v = p.take()[1]
        if v == "{":
            depth += 1
        elif v == "}":
            depth -= 1
    p.take("(")
    args = []
    while p.peek()[1] != ")":
        args.append(p.expr())
        p._comma()
    p.env = dict(zip(params, args + [None] * (len(params) - len(args))))
    p.i = body_start
    while True:
        if p.peek()[1] == "return":
            p.take()
            return p.expr()
        name = p.take()[1]
        container, key = p.env, name
        while p.peek()[1] in (".", "["):
            target = container.get(key) if isinstance(container, dict) else (
                container[key] if isinstance(container, list) and isinstance(key, int) and key < len(container) else None)
            if p.take()[1] == ".":
                key = p.take()[1]
            else:
                key = p.expr()
                p.take("]")
            container = target
        p.take("=")
        val = p.expr()
        if isinstance(container, list) and isinstance(key, int) and 0 <= key < 100000:
            container.extend([None] * (key + 1 - len(container)))
            container[key] = val
        elif isinstance(container, dict):
            container[key] = val
        if p.peek()[1] == ";":
            p.take(";")


# --------------------------------------------------------------------------
# Generic page metadata: JSON-LD, schema.org microdata/RDFa, Open Graph
# --------------------------------------------------------------------------

def _attr(tag, name):
    m = re.search(r'\b' + re.escape(name) + r'\s*=\s*("([^"]*)"|\'([^\']*)\')', tag, re.I)
    if not m:
        return None
    return html_lib.unescape(m.group(2) if m.group(2) is not None else m.group(3))


def page_metadata(page):
    """Collect schema.org and Open Graph product fields from static HTML."""
    meta = {"jsonld": [], "schema": {}, "og": {}}
    for m in re.finditer(r'<script[^>]+type\s*=\s*["\']application/ld\+json["\'][^>]*>(.*?)</script>', page, re.S | re.I):
        try:
            data = json.loads(m.group(1).strip())
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(node)
            elif isinstance(node, dict):
                t = node.get("@type")
                types = t if isinstance(t, list) else [t]
                if "Product" in types or "ProductGroup" in types:
                    meta["jsonld"].append(node)
                stack.extend(v for k, v in node.items() if k == "@graph" or k == "hasVariant")
    for m in re.finditer(r"<(?:div|meta|span|link)\b[^>]*>", page[:3_000_000], re.I):
        tag = m.group(0)
        prop = _attr(tag, "property") or _attr(tag, "itemprop") or _attr(tag, "name") or _attr(tag, "rel")
        if not prop:
            continue
        prop = prop.strip()
        value = _attr(tag, "content")
        if value is None:
            value = _attr(tag, "resource") or _attr(tag, "href")
        if value is None:
            continue
        low = prop.lower()
        if low.startswith("schema:"):
            meta["schema"].setdefault(low[7:], []).append(value)
        elif low.startswith(("og:", "product:")):
            meta["og"].setdefault(low, value)
        elif low in ("sku", "mpn", "gtin", "gtin8", "gtin12", "gtin13", "gtin14", "brand", "color", "name"):
            meta["schema"].setdefault(low, []).append(value)
    return meta


def _first(lst):
    return lst[0] if lst else ""


# --------------------------------------------------------------------------
# Products
# --------------------------------------------------------------------------

def _blank_product():
    return {
        "retailer": "", "storefront": "", "url": "", "page_ok": False, "page": "",
        "brand": "", "designer": "", "designer_checked": False,
        "family_id": "", "family_sku": "", "mpn": "", "variant_id": "", "color_id": "",
        "feed_item_id": "", "variant_sku": "", "gtins": [],
        "name": "", "style_name": "", "color_name": "", "color_key": "",
        "colors": {},            # normalized color -> {"name", "variant_id"}
        "sizes": [], "category": "",
        "list_price": "", "current_price": "", "currency": "",
        "availability": "", "on_sale_date": "",
        "attributes": [],        # [(label, value)]
        "bullets": [], "padding": "", "model": "", "size_chart": {}, "image": "",
        "notes": [],
    }


class GenericAdapter:
    """Any public product page that publishes schema.org Product data."""

    name = ""
    can_search = False
    code_prefixes = ()

    def owns(self, host):
        return False

    def allow_host(self, host, start_host):
        # Stay on the starting site (same registrable-ish domain).
        return _site(host) == _site(start_host)

    def parse_product(self, resp):
        p = _blank_product()
        page = resp.body
        p["url"], p["page"] = resp.url, page
        p["storefront"] = urllib.parse.urlsplit(resp.url).hostname or ""
        meta = page_metadata(page)
        ld = meta["jsonld"][0] if meta["jsonld"] else {}
        sch, og = meta["schema"], meta["og"]
        if not ld and not sch and og.get("og:type", "").lower() != "product":
            p["notes"].append("page publishes no product data (schema.org or Open Graph)")
            return p
        p["page_ok"] = resp.status == 200
        brand = ld.get("brand")
        if isinstance(brand, dict):
            brand = brand.get("name")
        elif isinstance(brand, list):
            brand = brand[0].get("name") if brand and isinstance(brand[0], dict) else _first(brand)
        p["brand"] = _s(brand) or _first(sch.get("brand", [])) or _s(og.get("product:brand"))
        p["retailer"] = _s(og.get("og:site_name")) or p["storefront"]
        p["name"] = _s(ld.get("name")) or _first(sch.get("name", [])) or _s(og.get("og:title"))
        p["color_name"] = _s(ld.get("color")) or _first(sch.get("color", [])) or _s(og.get("product:color"))
        p["color_key"] = _norm(p["color_name"])
        p["family_sku"] = _s(ld.get("sku")) or _first(sch.get("sku", []))
        p["mpn"] = _s(ld.get("mpn")) or _first(sch.get("mpn", []))
        for k in ("gtin", "gtin8", "gtin12", "gtin13", "gtin14"):
            for v in [ld.get(k)] + sch.get(k, []):
                v = re.sub(r"\D", "", _s(v))
                if v and v not in p["gtins"]:
                    p["gtins"].append(v)
        offers = ld.get("offers")
        if isinstance(offers, list):
            offers = offers[0] if offers else {}
        offers = offers if isinstance(offers, dict) else {}
        price = offers.get("price") or offers.get("highPrice") or _first(sch.get("price", [])) or \
            _first(sch.get("highprice", [])) or og.get("product:price:amount")
        cur = offers.get("priceCurrency") or _first(sch.get("pricecurrency", [])) or \
            og.get("product:price:currency") or og.get("product:price:currencyt") or ""
        p["currency"] = _s(cur)
        p["list_price"] = _s(price)
        avail = offers.get("availability") or _first(sch.get("availability", [])) or og.get("og:availability", "")
        p["availability"] = _s(avail).rsplit("/", 1)[-1]
        mat = ld.get("material") or _first(sch.get("material", []))
        if mat:
            p["attributes"].append(("Fabric", _s(mat)))
        img = ld.get("image")
        if isinstance(img, list):
            img = img[0] if img else ""
        if isinstance(img, dict):
            img = img.get("url")
        p["image"] = _s(img) or _first(sch.get("image", [])) or _s(og.get("og:image"))
        p["category"] = _s(ld.get("category"))
        p["notes"].append("read from the page's schema.org/Open Graph product data")
        return p


def _site(host):
    parts = (host or "").lower().split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in ("co", "com", "org", "net", "ac", "gov"):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


class AzazieAdapter(GenericAdapter):
    """azazie.com: tag QR short links, product pages, and site search."""

    name = "Azazie"
    can_search = True
    code_prefixes = (("AZ", "'AZ' prefix, Azazie tag format"),)
    sites = ("azazie.com", "azazie.ca")
    primary = "https://www.azazie.com"
    # Same product IDs, other storefronts; read when the US page is gone (e.g. clearance-only).
    fallback_storefronts = ("https://www.azazie.ca",)

    def owns(self, host):
        return _site(host) in self.sites

    def allow_host(self, host, start_host):
        return self.owns(host)

    def search_url(self, style):
        return f"{self.primary}/search?" + urllib.parse.urlencode({"q": style})

    def variant_url(self, storefront, variant_id):
        return f"{storefront}/products/x/{variant_id}"

    @staticmethod
    def ids_from_url(url):
        path = urllib.parse.urlsplit(url).path
        m = re.search(r"/products/([^/]+)/(\d+)/?$", path)
        return (m.group(1), m.group(2)) if m else ("", "")

    def parse_product(self, resp):
        page = resp.body
        try:
            state = parse_nuxt_state(page)
        except (ValueError, IndexError, KeyError, TypeError, RecursionError) as e:
            state = None
            _log(f"could not parse page state ({e.__class__.__name__}); using static metadata")
        if not isinstance(state, dict):
            p = GenericAdapter.parse_product(self, resp)
            p["retailer"] = self.name
            return p
        p = _blank_product()
        p["retailer"], p["url"], p["page"] = self.name, resp.url, page
        p["storefront"] = (urllib.parse.urlsplit(resp.url).hostname or "").replace("www.", "")
        data = (state.get("data") or [{}])[0] or {}
        st = state.get("state") or {}
        prod = st.get("product") or {}
        base = prod.get("baseInfo") or {}
        params = data.get("params") or {}
        if data.get("show404") or not base.get("goodsId"):
            p["family_id"] = _s(params.get("goodsId"))
            p["notes"].append(f"{p['storefront']} returns 'page not found' for this product")
            return p
        p["page_ok"] = resp.status == 200
        meta = page_metadata(page)
        sch = meta["schema"]
        info = base.get("brandInfo") or {}
        # The page's schema.org Brand block is the published brand; baseInfo.brand is usually empty.
        brand_md = re.search(r'rel="schema:Brand".{0,300}?property="schema:name"\s+content="([^"]*)"', page, re.S) or \
            re.search(r'rel="schema:Brand".{0,300}?content="([^"]*)"\s+property="schema:name"', page, re.S)
        p["brand"] = (html_lib.unescape(brand_md.group(1)).strip() if brand_md else "") or _s(base.get("brand"))
        if not p["brand"]:
            p["notes"].append("page names no brand")
        credit = _s(info.get("name"))
        p["designer"] = credit if credit and _norm(credit) != _norm(p["brand"]) else ""
        p["designer_checked"] = True
        p["family_id"] = _s(base.get("goodsId"))
        p["family_sku"] = _first(sch.get("sku", []))
        p["mpn"] = _first(sch.get("mpn", []))
        p["variant_id"] = _s(base.get("goodsStyleId"))
        p["color_id"] = _s(base.get("colorId"))
        p["name"] = _s(base.get("goodsName") or base.get("shownGoodsName"))
        origin = _s(base.get("originGoodsName"))
        if "{color}" in origin:
            p["style_name"] = origin.split("{color}")[0].strip()
        p["color_name"] = _s(base.get("shownColor"))
        p["color_key"] = _norm(base.get("color") or p["color_name"])
        p["category"] = _s(base.get("catName") or base.get("defaultCatName"))
        style_info = prod.get("styleInfo") or {}
        color_info = style_info.get("color") or {}
        for key, ent in (base.get("goodsStyleIdInfo") or {}).items():
            name = _s((color_info.get(key) or {}).get("name")) or key.replace("_", " ")
            p["colors"][_norm(key)] = {"name": name, "variant_id": _s((ent or {}).get("goodsStyleId"))}
        p["sizes"] = [_s(s.get("name")) for s in (style_info.get("size") or []) if isinstance(s, dict)]
        dl = data.get("dataLayerInfo") or {}
        items = (((dl.get("pinterest_tag_event_detail") or {}).get("line_items")) or [{}])
        p["feed_item_id"] = _s((items[0] or {}).get("product_id"))
        p["currency"] = _s(st.get("currencyCode")) or _first(sch.get("pricecurrency", []))
        p["list_price"] = _s(base.get("noDealPrice"))
        p["current_price"] = _s(base.get("shopPrice"))
        avail = []
        if base.get("onlyHasClearance"):
            avail.append("clearance only (final sale)")
        if base.get("isDelete"):
            avail.append("marked deleted")
        if base.get("isDisplay") == 0:
            avail.append("hidden from listings")
        md_avail = _first(sch.get("availability", [])).rsplit("/", 1)[-1]
        if md_avail:
            avail.append(f"page availability: {md_avail}")
        p["availability"] = "; ".join(avail)
        if base.get("onSaleTime"):
            try:
                p["on_sale_date"] = datetime.fromtimestamp(int(base["onSaleTime"]), timezone.utc).date().isoformat()
            except (ValueError, OverflowError, OSError):
                pass
        for d in ((data.get("detailsInfo") or {}).get("trackShowDetails") or prod.get("trackShowDetails") or []):
            if not isinstance(d, dict):
                continue
            label = _s(d.get("name")) or _s(d.get("key"))
            # shown_value is "<span>Label :</span> value" plus an optional <div> hover tooltip.
            shown = _strip_tags(re.sub(r"<div\b.*", "", d.get("shown_value") or "", flags=re.S | re.I))
            value = shown.split(":", 1)[1] if ":" in shown else _s(d.get("attr_value"))
            value = re.sub(r"\s+", " ", value).strip()
            if label and value:
                p["attributes"].append((label, value))
        text = _strip_tags(base.get("goodsDetails") or "")
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("•"):
                b = line.lstrip("• ").strip()
                if re.match(r"padding\s*:", b, re.I):
                    p["padding"] = b.split(":", 1)[1].strip()
                elif re.match(r"model is", b, re.I):
                    p["model"] = b
                elif not re.match(r"style\s*:", b, re.I):
                    p["bullets"].append(b)
        chart = style_info.get("sizeChart") or {}
        for unit in ("inch", "cm"):
            for row in chart.get(unit) or []:
                if not isinstance(row, dict):
                    continue
                parts = [f"{_s(x.get('name')).lower()} {_s(x.get('value'))}"
                         for x in row.get("sizeDetail") or [] if isinstance(x, dict) and _s(x.get("value"))]
                p["size_chart"].setdefault(_size_key(_s(row.get("name"))), {})[unit] = " / ".join(parts)
        p["image"] = _s((data.get("seoInfo") or {}).get("ogImage")) or _first(sch.get("image", []))
        gt = re.findall(r'\b(?:gtin(?:8|12|13|14)?|upc|ean)"?\s*[:=]\s*"?(\d{8,14})\b', page, re.I)
        p["gtins"] = sorted(g for g in set(gt) if _gtin_valid(g))
        return p

    def parse_search(self, resp):
        """Return [{family_id, name, url}] from a search results page."""
        try:
            state = parse_nuxt_state(resp.body)
        except (ValueError, IndexError, KeyError, TypeError, RecursionError):
            state = None
        out = []
        if isinstance(state, dict):
            lst = ((state.get("state") or {}).get("list") or {}).get("prodList") or []
            for e in lst:
                if isinstance(e, dict) and e.get("goodsId") and e.get("goodsUrl"):
                    out.append({"family_id": _s(e["goodsId"]), "name": _s(e.get("goodsName")),
                                "url": urllib.parse.urljoin(self.primary, e["goodsUrl"].split("?")[0])})
        else:
            for m in re.finditer(r'href="(/products/[^"?]+/\d+)', resp.body):
                out.append({"family_id": "", "name": "", "url": urllib.parse.urljoin(self.primary, m.group(1))})
        return out


ADAPTERS = [AzazieAdapter()]
_GENERIC = GenericAdapter()


def _adapter_for_host(host):
    for a in ADAPTERS:
        if a.owns(host):
            return a
    return None


# --------------------------------------------------------------------------
# Matching a fetched product against the row's tag
# --------------------------------------------------------------------------

def _style_check(row_style, p):
    if not row_style.strip():
        return "not_on_tag"
    if not p["page_ok"]:
        return "not_checked"
    want = _norm(row_style)
    if p["style_name"]:
        return "match" if _norm(p["style_name"]) == want else "mismatch"
    name = _norm(p["name"])
    return "match" if name == want or name.startswith(want + "_") or ("_" + want + "_") in ("_" + name + "_") else "mismatch"


def _color_check(row_color, p):
    if not row_color.strip():
        return "not_on_tag"
    if not p["page_ok"]:
        return "not_checked"
    want = _norm(row_color)
    if p["color_key"] or p["color_name"]:
        return "match" if want in (p["color_key"], _norm(p["color_name"])) else "mismatch"
    return "match" if ("_" + want + "_") in ("_" + _norm(p["name"]) + "_") else "not_checked"


def _size_check(row_size, p):
    if not row_size.strip():
        return "not_on_tag"
    if not p["sizes"]:
        return "not_checked"
    return "offered" if _size_key(row_size) in {_size_key(s) for s in p["sizes"]} else "not_offered"


def _variant_for_color(p, row_color):
    want = _norm(row_color)
    if want in p["colors"]:
        return p["colors"][want]
    for ent in p["colors"].values():
        if _norm(ent["name"]) == want:
            return ent
    return None


def _slug_check(slug, row_style, row_color):
    """Style/color check from a product URL slug when the page itself is unavailable."""
    s = "_" + _norm(slug) + "_"
    style = "not_on_tag" if not row_style.strip() else ("match" if s.startswith("_" + _norm(row_style) + "_") else "mismatch")
    color = "not_on_tag" if not row_color.strip() else ("match" if ("_" + _norm(row_color) + "_") in s else "mismatch")
    return style, color


# --------------------------------------------------------------------------
# Per-row resolution
# --------------------------------------------------------------------------

_BASIS_LABEL = {"tag_qr": "tag QR link", "product_url": "supplied product_url", "official_search": "official site search"}


class _Outcome:
    def __init__(self):
        self.status = ""
        self.basis = ""
        self.confidence = "none"
        self.notes = []
        self.product = None
        self.adapter = None
        self.sources = []
        self.style_check = "not_checked"
        self.color_check = "not_checked"
        self.size_check = "not_checked"
        self.slug_ids = ("", "")


def _fetch_product(session, adapter, url, start_host):
    """Fetch a product page, falling back to other storefronts if the first says 'not found'."""
    resp, chain = session.follow(url, lambda h: adapter.allow_host(h, start_host))
    owner = _adapter_for_host(urllib.parse.urlsplit(resp.url).hostname or "")
    if owner is not None and owner is not adapter:
        adapter = owner
    if resp.status not in (200, 404, 410):
        raise FetchError(f"HTTP {resp.status} from {urllib.parse.urlsplit(resp.url).hostname}")
    p = adapter.parse_product(resp)
    sources = list(chain)
    if not p["page_ok"] and getattr(adapter, "fallback_storefronts", ()):
        path = urllib.parse.urlsplit(resp.url).path
        for store in adapter.fallback_storefronts:
            alt = store + path
            if alt == resp.url:
                continue
            try:
                r2, ch2 = session.follow(alt, lambda h: adapter.allow_host(h, start_host))
            except FetchError as e:
                p["notes"].append(f"fallback {store} failed: {e}")
                continue
            sources.extend(ch2)
            if r2.status == 200:
                p2 = adapter.parse_product(r2)
                if p2["page_ok"]:
                    p2["notes"] = p["notes"] + [f"read from {p2['storefront']} instead (same product ID); prices there are in {p2['currency'] or 'local currency'}"]
                    if not p2["family_id"]:
                        p2["family_id"] = p["family_id"]
                    return p2, sources, adapter
    return p, sources, adapter


def _check(out, p, row):
    out.style_check = _style_check(row["style"], p)
    out.color_check = _color_check(row["tagged_color"], p)
    out.size_check = _size_check(row["us_size"], p)


def _resolve_link(session, row, url, basis):
    """Resolve a tag QR link or a supplied product URL for one row."""
    out = _Outcome()
    out.basis = basis
    why = url_refusal(url)
    if why:
        out.status, out.notes = "unsupported", [f"{_BASIS_LABEL[basis]} not fetched: {why}"]
        return out
    host = urllib.parse.urlsplit(url).hostname.lower()
    adapter = _adapter_for_host(host) or _GENERIC
    try:
        p, sources, adapter = _fetch_product(session, adapter, url, host)
    except BudgetExceeded as e:
        out.status, out.notes = "error", [str(e)]
        return out
    except FetchError as e:
        out.status, out.notes = "error", [f"{_BASIS_LABEL[basis]}: {e}"]
        return out
    out.adapter, out.product, out.sources = adapter, p, sources
    out.notes.extend(p["notes"])
    if isinstance(adapter, AzazieAdapter):
        out.slug_ids = adapter.ids_from_url(sources[-1] if sources else url)
        if p["page_ok"] and not out.slug_ids[1]:
            out.slug_ids = adapter.ids_from_url(p["url"])
    _check(out, p, row)
    if not p["page_ok"]:
        out.status = "page_unavailable"
        slug, vid = out.slug_ids
        if slug:
            out.style_check, out.color_check = _slug_check(slug, row["style"], row["tagged_color"])
            out.notes.append("style/color checked against the product URL only")
        if "mismatch" in (out.style_check, out.color_check):
            out.status = "conflict"
        return out
    if basis != "tag_qr" and out.style_check == "match" and out.color_check == "mismatch":
        # A looked-up page for the right style but another color: switch to the tagged color.
        v = _variant_for_color(p, row["tagged_color"])
        if v and v["variant_id"] and isinstance(adapter, AzazieAdapter):
            alt = adapter.variant_url(adapter.primary if "azazie.com" in p["storefront"] else "https://www." + p["storefront"],
                                      v["variant_id"])
            try:
                p2, s2, adapter = _fetch_product(session, adapter, alt, host)
                out.sources.extend(s2)
                if p2["page_ok"]:
                    out.product = p = p2
                    out.notes.append("switched to the tagged color's variant of the same style")
                    _check(out, p, row)
            except (FetchError, BudgetExceeded) as e:
                out.notes.append(f"could not open the tagged color's variant: {e}")
    if "mismatch" in (out.style_check, out.color_check):
        out.status = "conflict"
        what = []
        if out.style_check == "mismatch":
            what.append(f"tag style {row['style']!r} vs page {p['style_name'] or p['name']!r}")
        if out.color_check == "mismatch":
            what.append(f"tag color {row['tagged_color']!r} vs page {p['color_name']!r}")
        out.notes.append(f"{_BASIS_LABEL[basis]} leads to a product that contradicts the tag ({'; '.join(what)}); not attached")
        return out
    out.status = "matched"
    if basis == "tag_qr":
        out.confidence = "verified" if out.style_check == "match" and out.color_check == "match" else "probable"
    else:
        out.confidence = "probable" if out.style_check == "match" else "none"
        if out.style_check != "match":
            out.status = "not_found"
            out.notes.append("supplied product URL could not be checked against a printed style; not attached")
    return out


def _search(session, adapter, row):
    """Official site search by printed style; accept only a unique family offering the tagged color."""
    out = _Outcome()
    out.basis, out.adapter = "official_search", adapter
    style, color = row["style"].strip(), row["tagged_color"].strip()
    url = adapter.search_url(style)
    try:
        resp, chain = session.follow(url, lambda h: adapter.allow_host(h, urllib.parse.urlsplit(url).hostname))
    except (FetchError, BudgetExceeded) as e:
        out.status, out.notes = "error", [f"official search: {e}"]
        return out
    out.sources = chain
    hits = adapter.parse_search(resp) if resp.status == 200 else []
    want = _norm(style)
    families = {}
    for h in hits:
        nm = _norm(h["name"]) or _norm(adapter.ids_from_url(h["url"])[0])
        if nm == want or nm.startswith(want + "_"):
            families.setdefault(h["family_id"] or h["url"], h)
    if not families:
        out.status = "not_found"
        out.notes.append(f"official search found no {adapter.name} style named {style!r}")
        return out
    matches = []
    for h in list(families.values())[:MAX_SEARCH_FAMILIES]:
        try:
            p, src, _ = _fetch_product(session, adapter, h["url"], urllib.parse.urlsplit(h["url"]).hostname)
        except (FetchError, BudgetExceeded) as e:
            out.notes.append(f"search hit could not be read: {e}")
            continue
        out.sources.extend(src)
        if not p["page_ok"] or _style_check(style, p) != "match":
            continue
        v = _variant_for_color(p, color) if color else None
        if color and not v and _color_check(color, p) == "match":
            v = {"name": p["color_name"], "variant_id": p["variant_id"]}
        matches.append((p, v))
    if len(families) > MAX_SEARCH_FAMILIES:
        out.notes.append(f"{len(families)} families named {style!r}; only {MAX_SEARCH_FAMILIES} checked")
    with_color = [(p, v) for p, v in matches if v]
    if not color:
        out.status = "ambiguous" if matches else "not_found"
        out.notes.append("no printed color on the tag, so a color variant cannot be chosen; not attached")
        return out
    if len(with_color) > 1 or (len(with_color) == 1 and len(families) > MAX_SEARCH_FAMILIES):
        out.status = "ambiguous"
        out.notes.append(f"{len(with_color)} {adapter.name} families named {style!r} offer {color!r}; not attached")
        return out
    if not with_color:
        out.status = "not_found"
        out.notes.append(f"{adapter.name} style {style!r} found, but not in color {color!r}; not attached")
        return out
    p, v = with_color[0]
    if v["variant_id"] and v["variant_id"] != p["variant_id"]:
        try:
            store = adapter.primary if "azazie.com" in p["storefront"] else "https://www." + p["storefront"]
            p2, src, _ = _fetch_product(session, adapter, adapter.variant_url(store, v["variant_id"]),
                                        urllib.parse.urlsplit(store).hostname)
            out.sources.extend(src)
            if p2["page_ok"]:
                p = p2
            else:
                out.notes.append("tagged color's page unavailable; family-level data only")
                p = dict(p, variant_id=v["variant_id"], color_name=v["name"], color_key=_norm(v["name"]),
                         color_id="", feed_item_id="", image="")
        except (FetchError, BudgetExceeded) as e:
            out.notes.append(f"tagged color's page could not be read: {e}")
            p = dict(p, variant_id=v["variant_id"], color_name=v["name"], color_key=_norm(v["name"]),
                     color_id="", feed_item_id="", image="")
    out.product = p
    out.notes.extend(n for n in p["notes"] if n not in out.notes)
    _check(out, p, row)
    if "mismatch" in (out.style_check, out.color_check):
        out.status = "conflict"
        out.notes.append("search result contradicts the tag; not attached")
        return out
    out.status, out.confidence = "matched", "probable"
    out.notes.append(f"matched by printed style and color via {adapter.name} site search; the tag's own link was not used")
    return out


def _search_adapter(row):
    """Which retailer may be searched for this row, from this row's own evidence only."""
    hint = _norm(row.get("retailer_hint", ""))
    for a in ADAPTERS:
        if not a.can_search:
            continue
        if hint and hint == _norm(a.name):
            return a, f"row names {a.name} as the retailer"
        code = (row.get("code128_value") or "").strip().upper()
        for prefix, label in a.code_prefixes:
            if code.startswith(prefix) and len(code) > len(prefix) + 3:
                return a, f"the row's own barcode has the {label}"
    return None, ""


def _resolve_row(session, row):
    qr, purl = row["tag_qr_url"].strip(), row["product_url"].strip()
    tried = []
    primary = None
    if qr:
        primary = _resolve_link(session, row, qr, "tag_qr")
        if primary.status in ("matched", "conflict"):
            if purl and primary.status == "matched":
                other = _resolve_link(session, row, purl, "product_url")
                if other.product and other.product.get("variant_id") and primary.product.get("variant_id") \
                        and other.product["variant_id"] != primary.product["variant_id"]:
                    primary.notes.append("supplied product_url points to a different variant than the tag QR; the QR was used")
            return primary
        tried.append(primary)
    if purl:
        o = _resolve_link(session, row, purl, "product_url")
        searchable = row["style"].strip() and _search_adapter(row)[0] is not None
        if o.status == "matched" or (o.status == "conflict" and not searchable) or \
                (o.status == "page_unavailable" and not tried):
            o.notes = [n for t in tried for n in t.notes] + o.notes
            return o
        tried.append(o)
    if row["style"].strip():
        adapter, why = _search_adapter(row)
        if adapter is not None:
            o = _search(session, adapter, row)
            o.notes.insert(0, f"searched {adapter.name} because {why}")
            o.notes = [n for t in tried for n in t.notes] + o.notes
            if o.status in ("matched", "conflict", "ambiguous") or not tried:
                return o
            tried.append(o)
    if tried:
        best = next((t for t in tried if t.status == "page_unavailable"), tried[0])
        if best is not tried[0]:
            best.notes = [n for t in tried for n in t.notes if n not in best.notes] + best.notes
        else:
            best.notes = [n for t in tried for n in t.notes]
        return best
    out = _Outcome()
    if not row["style"].strip():
        out.status = "skipped"
        out.notes.append("no tag link, product URL, or printed style to look up")
    else:
        out.status = "not_found"
        out.notes.append("no tag link or product URL, and no retailer evidence on this row to choose a site to search "
                         "(pass product_url from an official lookup to enrich it)")
    return out


# --------------------------------------------------------------------------
# Row output
# --------------------------------------------------------------------------

def _row_fields(row, out, fetched_at):
    f = {c: "" for c in COLUMNS}
    hints = tuple(h for a in ADAPTERS for h in a.code_prefixes)
    f["tag_barcode_type"] = classify_barcode(row["code128_value"], hints)
    f["enrichment_status"] = out.status
    f["enrichment_match_basis"] = out.basis if out.status in ("matched", "conflict", "page_unavailable") else ""
    f["enrichment_confidence"] = out.confidence
    f["tag_style_check"], f["tag_color_check"], f["tag_size_check"] = out.style_check, out.color_check, out.size_check
    f["retailer_source_urls"] = " | ".join(dict.fromkeys(out.sources))
    f["designer_status"] = "not_checked"
    f["brand_status"] = "not_observed"
    f["exact_variant_sku_status"] = "not_checked"
    p = out.product
    notes = list(out.notes)

    tag_gtin = re.sub(r"\D", "", row["code128_value"]) if f["tag_barcode_type"].startswith("GTIN") else ""
    if tag_gtin:
        f["gtin"], f["gtin_source"] = tag_gtin, "tag barcode (valid GS1 check digit)"

    if p is not None and (p["page_ok"] or out.status == "page_unavailable"):
        f["retailer_fetched_at"] = fetched_at
        f["retailer_storefront"] = p["storefront"]
    if out.status == "page_unavailable" and out.adapter is not None:
        # Identifiers that come from the link itself, without a product page.
        f["retailer"] = out.adapter.name
        f["retailer_product_url"] = out.sources[-1] if out.sources else ""
        f["catalog_variant_id"] = out.slug_ids[1]
        f["catalog_family_id"] = p["family_id"] if p else ""
        if out.basis == "tag_qr" and out.adapter.name and "mismatch" not in (out.style_check, out.color_check):
            f["brand_status"] = "probable"
            f["brand_basis"] = f"the tag's own QR link redirects to a {out.adapter.name} product URL, but the page itself is unavailable"
            f["brand"] = out.adapter.name
        f["identifier_note"] = "variant ID read from the product URL; family ID from the 'not found' page's request data (probable)"

    if out.status == "matched" and p is not None:
        f["retailer"] = p["retailer"]
        f["retailer_product_url"] = p["url"]
        f["catalog_product_name"] = p["name"]
        f["catalog_style_name"] = p["style_name"]
        f["catalog_color"] = p["color_name"]
        f["catalog_category"] = p["category"]
        f["catalog_family_id"] = p["family_id"]
        f["catalog_family_sku"] = p["family_sku"]
        f["catalog_mpn"] = p["mpn"]
        f["catalog_variant_id"] = p["variant_id"]
        f["catalog_color_id"] = p["color_id"]
        f["catalog_feed_item_id"] = p["feed_item_id"]
        f["exact_variant_sku"] = p["variant_sku"]
        f["exact_variant_sku_status"] = "published" if p["variant_sku"] else "not_published"
        if p["gtins"]:
            if tag_gtin and tag_gtin.lstrip("0") not in {g.lstrip("0") for g in p["gtins"]}:
                notes.append("tag GTIN differs from the GTIN(s) on the retailer page")
            elif not tag_gtin and len(p["gtins"]) == 1:
                f["gtin"], f["gtin_source"] = p["gtins"][0], "retailer page"
            elif not tag_gtin:
                f["gtin_source"] = f"retailer page lists {len(p['gtins'])} GTINs (size level); none chosen"
        cur = p["currency"]
        f["price_currency"] = cur
        f["list_price"] = _fmt_price(p["list_price"], cur)
        if p["current_price"] and _s(p["current_price"]) != _s(p["list_price"]):
            f["current_price"] = _fmt_price(p["current_price"], cur)
        f["catalog_availability"] = p["availability"]
        f["catalog_on_sale_date"] = p["on_sale_date"]
        f["catalog_sizes_offered"] = " ".join(p["sizes"])
        attrs = dict((_norm(k), v) for k, v in p["attributes"])
        for col, keys in (("silhouette", ("silhouette",)), ("neckline", ("neckline",)), ("sleeves", ("sleeves", "sleeve")),
                          ("length", ("length",)), ("fabric", ("fabric", "material")), ("features", ("features",)),
                          ("occasions", ("shop_by_occasion", "occasion", "occasions"))):
            f[col] = next((attrs[k] for k in keys if k in attrs), "")
        f["catalog_attributes"] = "; ".join(f"{k}: {v}" for k, v in p["attributes"])
        f["construction_details"] = "; ".join(p["bullets"])
        f["padding"] = p["padding"]
        f["model_info"] = p["model"]
        chart = p["size_chart"].get(_size_key(row["us_size"])) if row["us_size"].strip() else None
        if chart:
            if chart.get("inch"):
                f["size_chart_tag_size_in"] = chart["inch"] + " (retailer chart for the tag size; not measured)"
            if chart.get("cm"):
                f["size_chart_tag_size_cm"] = chart["cm"] + " (retailer chart for the tag size; not measured)"
        f["catalog_image_url"] = p["image"]
        if p["brand"]:
            f["brand"] = p["brand"]
            if out.basis == "tag_qr" and out.confidence == "verified":
                f["brand_status"] = "verified"
                f["brand_basis"] = "the tag's own QR opens this product page, and its style and color match the tag"
            else:
                f["brand_status"] = "probable"
                f["brand_basis"] = {
                    "tag_qr": "the tag's own QR opens this product page; style or color not printed on the tag to cross-check",
                    "product_url": "a supplied product page matches the printed style and color",
                    "official_search": "the printed style and color match a product found by the retailer's site search",
                }.get(out.basis, "")
        if p["designer_checked"]:
            f["designer"] = p["designer"]
            f["designer_status"] = "credited" if p["designer"] else "not_credited_on_page"
        ids = []
        if f["catalog_family_id"]:
            ids.append("catalog_family_id is one product across all colors")
        if f["catalog_variant_id"]:
            ids.append("catalog_variant_id is one color of it")
        if not p["variant_sku"]:
            ids.append("no size-level SKU is published")
        if row["retail_id"].strip() or row["code128_value"].strip():
            ids.append("retail_id and code128_value are unit-level tag codes")
        f["identifier_note"] = "; ".join(ids)
        codes = []
        for label, code in (("retail_id", row["retail_id"].strip()), ("code128_value", row["code128_value"].strip())):
            hit = _code_on_page(code, p["page"])
            if hit is not None:
                codes.append(f"{label} {'found' if hit else 'not found'}")
        f["tag_codes_on_retailer_page"] = "; ".join(codes) + (" (checked locally)" if codes else "")
        if out.size_check == "not_offered":
            notes.append(f"tag size {row['us_size']} is not in the retailer's size list")
    f["enrichment_note"] = "; ".join(dict.fromkeys(n for n in notes if n))
    return f


def _batch_context(rows, outcomes):
    """Brand evidence counted across each donation batch. Context only; never assigned to a row."""
    groups = {}
    for row, out in zip(rows, outcomes):
        key = row.get("donation_batch", "") or ""
        g = groups.setdefault(key, {"rows": 0, "with_link": 0, "brands": {}})
        g["rows"] += 1
        if row["tag_qr_url"].strip():
            g["with_link"] += 1
            if out.basis == "tag_qr" and out.status in ("matched", "page_unavailable") and out.adapter is not None:
                name = (out.product or {}).get("brand") or out.adapter.name
                if name:
                    g["brands"][name] = g["brands"].get(name, 0) + 1
    text = {}
    for key, g in groups.items():
        label = key or "this batch"
        if g["brands"]:
            parts = [f"{n} of {g['rows']} rows have a tag QR resolving to {b}" for b, n in sorted(g["brands"].items())]
            text[key] = f"{label}: " + "; ".join(parts) + ". Batch context only; not evidence for any single row."
        else:
            text[key] = f"{label}: no tag QR resolved to a retailer"
    return text


def _row_view(item):
    v = {k: _s(item.get(k)) for k in ("inventory_number", "style", "tagged_color", "us_size", "retail_id",
                                      "code128_value", "tag_qr_url", "product_url", "donation_batch")}
    v["retailer_hint"] = _s(item.get("retailer_hint") or item.get("retailer_lookup"))
    return v


def enrich_items(items, fetcher=None, budget_seconds=DEFAULT_BUDGET_SECONDS, max_workers=4, now=None):
    """Return a new list of dicts: each input row unchanged, plus the columns in ``COLUMNS``.

    ``fetcher(url, timeout=...) -> Response`` may be injected for tests. Rows are
    processed concurrently (``max_workers``) within ``budget_seconds`` overall.
    """
    if not isinstance(items, list):
        raise TypeError("items must be a list of dicts")
    for it in items:
        if not isinstance(it, dict):
            raise TypeError("each item must be a dict")
    rows = [_row_view(it) for it in items]
    session = _Session(fetcher or HttpFetcher(), budget_seconds, max_requests=40 + 12 * len(items))
    fetched_at = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def work(row):
        try:
            return _resolve_row(session, row)
        except BudgetExceeded as e:
            o = _Outcome()
            o.status, o.notes = "error", [str(e)]
            return o
        except Exception as e:  # keep the batch alive; report the row
            _log(f"row failed: {e.__class__.__name__}: {e}")
            o = _Outcome()
            o.status, o.notes = "error", [f"internal error: {e.__class__.__name__}"]
            return o

    if rows:
        with ThreadPoolExecutor(max_workers=max(1, min(max_workers, len(rows)))) as pool:
            outcomes = list(pool.map(work, rows))
    else:
        outcomes = []
    context = _batch_context(rows, outcomes)
    result = []
    for item, row, out in zip(items, rows, outcomes):
        fields = _row_fields(row, out, fetched_at)
        fields["batch_brand_context"] = context.get(row["donation_batch"], "")
        new = dict(item)
        for c in COLUMNS:
            if c not in new:
                new[c] = fields[c]
        result.append(new)
    return result
