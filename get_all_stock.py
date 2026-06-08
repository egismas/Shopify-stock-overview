import requests
from dotenv import load_dotenv

load_dotenv("ignore/.env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

SHOPIFY_API_VERSION = "2026-04"
PAGE_SIZE = 250  # max allowed by Shopify

# ----

class ShopifyClient:
    def __init__(self, domain: str, access_token: str):
        self.base = f"https://{domain}/admin/api/{SHOPIFY_API_VERSION}"
        self.session = requests.Session()
        self.session.headers.update({
            "X-Shopify-Access-Token": access_token,
            "Content-Type": "application/json",
        })

    def _get(self, path: str, params: dict | None = None) -> requests.Response:
        url = f"{self.base}{path}"
        while True:
            resp = self.session.get(url, params=params)
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                log.warning("Rate limited — retrying in %.1fs", retry_after)
                time.sleep(retry_after)
                continue
            resp.raise_for_status()
            return resp

    def fetch_products(self) -> list[dict]:
        """Fetch all products, handling Shopify cursor-based pagination."""
        products: list[dict] = []
        params: dict[str, Any] = {"limit": PAGE_SIZE}

        while True:
            resp = self._get("/products.json", params=params)
            batch = resp.json().get("products", [])
            products.extend(batch)
            log.info("  fetched %d products (total so far: %d)", len(batch), len(products))

            # Follow the Link header for the next page
            link_header = resp.headers.get("Link", "")
            next_url = _parse_next_link(link_header)
            if not next_url:
                break

            # The next URL already includes the page_info cursor
            params = {"limit": PAGE_SIZE, "page_info": _extract_page_info(next_url)}

        return products

def _parse_next_link(link_header: str) -> str | None:
    """Extract the 'next' URL from a Shopify Link header."""
    for part in link_header.split(","):
        part = part.strip()
        if 'rel="next"' in part:
            return part.split(";")[0].strip().lstrip("<").rstrip(">")
    return None

def _extract_page_info(url: str) -> str:
    from urllib.parse import urlparse, parse_qs
    return parse_qs(urlparse(url).query).get("page_info", [""])[0]