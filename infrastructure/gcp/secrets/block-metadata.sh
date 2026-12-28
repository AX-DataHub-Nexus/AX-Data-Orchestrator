#!/usr/bin/env bash
# UNTESTED: not run on the GCE VM yet. Review C1 item 3: no container may reach the metadata server
# (169.254.169.254) except for DNS on 53, which GCE serves from the same address. The raw table's PREROUTING sees
# every forwarded container packet and does not depend on Docker's chains, so it holds before Docker starts.
# Host processes (fetch-kek.sh) go through OUTPUT, not PREROUTING, and are unaffected. Idempotent.
set -euo pipefail
for proto in tcp udp; do
  rule=(PREROUTING -d 169.254.169.254/32 -p "$proto" ! --dport 53 -j DROP)
  iptables -t raw -C "${rule[@]}" 2>/dev/null || iptables -t raw -I "${rule[@]}"
done
echo "block-metadata: containers cannot reach 169.254.169.254 (except DNS)"
