DOMAIN = "clockify"
API_BASE_URL = "https://api.clockify.me/api/v1"
# Free-plan workspaces are limited to 30 API requests per hour, so poll gently.
DEFAULT_SCAN_INTERVAL = 300
MIN_SCAN_INTERVAL = 60
MAX_SCAN_INTERVAL = 3600
CONF_SCAN_INTERVAL = "scan_interval"
# Projects/clients rarely change; refetch them this often (seconds).
METADATA_REFRESH_INTERVAL = 6 * 3600
# Back-off after a 429 when Clockify sends no Retry-After header (seconds).
RATE_LIMIT_BACKOFF = 900
RECENT_ENTRIES_LIMIT = 10
