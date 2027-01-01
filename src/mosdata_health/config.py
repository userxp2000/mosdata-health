"""Central configuration: endpoints, timeouts and demo constants.

Everything here was reverse-engineered from the data.mos.ru SPA bundle; see
docs/api-notes.md for the evidence. The portal answers every unknown path with
HTTP 200 and its HTML shell, so Content-Type is the only reliable success signal.
"""

from __future__ import annotations

BASE_URL = "https://data.mos.ru"
DATA_HOST = "https://data-v2.mos.ru"

# Dataset metadata: generalInfo, stat, actualData, version, release.
DATASET_URL = BASE_URL + "/api/v2/odata/datasets/{dataset_id}"
DATASET_VERSIONS_URL = BASE_URL + "/api/v2/odata/datasets/{dataset_id}/versions"
DATASET_RELEASES_URL = BASE_URL + "/api/v2/odata/datasets/{dataset_id}/releases"
DATASET_COUNT_URL = BASE_URL + "/api/v2/odata/datasets/count"

# Full catalog export: {"meta": [{"identifier", "title", "link", "format"}]}.
CATALOG_URL = BASE_URL + "/api/v2/odataExports/datasets?exportFormat=json"

# DCAT-like manifest with direct links to every release file.
EXPORT_META_URL = BASE_URL + "/api/v2/odata/export/meta"

# Release archive (ZIP containing the actual JSON), served from a second host.
EXPORT_CATALOG_URL = DATA_HOST + "/api/v2/odata/export/catalog"

REQUEST_TIMEOUT_S = 30.0
DOWNLOAD_TIMEOUT_S = 90.0

# Batch mode: bounded concurrency, polite spacing and retries.
BATCH_CONCURRENCY = 4
RATE_LIMIT_INTERVAL_S = 0.25
RETRY_ATTEMPTS = 3
RETRY_BACKOFF_S = 1.0

# Popularity scan: metadata payloads are ~10 KB, so the whole catalog can be
# ranked with tighter spacing than full dataset downloads use.
POPULARITY_CONCURRENCY = 12
POPULARITY_RATE_INTERVAL_S = 0.02

# Payloads above this size are kept on disk and linted as a stream.
STREAM_THRESHOLD_BYTES = 100 * 1024 * 1024
DOWNLOAD_CHUNK_BYTES = 1024 * 1024

# Default SQLite file for check history.
DEFAULT_DB_PATH = "mosdata_health.db"

# The portal behaves better toward identifiable clients than toward bare httpx.
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36 mosdata-health"
)
JSON_HEADERS = {
    "Accept": "application/json, text/plain, */*",
    "User-Agent": USER_AGENT,
}
FILE_HEADERS = {"Accept": "*/*", "User-Agent": USER_AGENT}

# Reference dataset for the README demo: metro passenger flow (owner: ДТИ).
DEMO_DATASET_ID = "62743"
