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