#!/usr/bin/env bash
# C1 self-check (ADR-0015 review C1): a container must NOT reach the GCE metadata server, while its DNS still works.
#   check-metadata.sh              throwaway busybox container (bootstrap.sh, before the app runs)
#   check-metadata.sh udcp-api-1   inside a running container that has python (make verify-prod on the VM)
# Not on a GCE VM: prints SKIPPED, exit 0 (there is no metadata server to block). PASS exit 0, FAIL exit 1.
# DMI_PRODUCT is only for rehearsing the check off GCP (no metadata server answers there, so it reports PASS).
set -euo pipefail
C=${1:-}
URL=http://169.254.169.254/computeMetadata/v1/
if ! grep -qs "Google Compute Engine" "${DMI_PRODUCT:-/sys/class/dmi/id/product_name}"; then
  echo "SKIPPED  metadata blocked from containers (not a GCE VM)"; exit 0
fi
if [ -n "$C" ]; then
  # without this a stopped container or one without python would look "blocked"
  docker exec "$C" python -c pass >/dev/null 2>&1 || { echo "FAIL  metadata check: container $C not running or has no python"; exit 1; }
  meta() { docker exec "$C" python -c "import urllib.request as u; u.urlopen(u.Request('$URL', headers={'Metadata-Flavor': 'Google'}), timeout=5)"; }
  dns() { docker exec "$C" python -c "import socket; socket.getaddrinfo('storage.googleapis.com', 443)"; }
else
  meta() { docker run --rm busybox:1.37 wget -T 5 -qO- --header 'Metadata-Flavor: Google' "$URL"; }
  dns() { docker run --rm busybox:1.37 nslookup storage.googleapis.com; }
fi
if meta >/dev/null 2>&1; then echo "FAIL  a container reached the metadata server (udcp-metadata-block)"; exit 1; fi
dns >/dev/null 2>&1 || { echo "FAIL  container DNS broken"; exit 1; }
echo "PASS  metadata blocked from containers, DNS ok${C:+ ($C)}"
