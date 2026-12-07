#!/usr/bin/env bash
# Default-deny firewall for the Ubuntu Docker host.
#  * SSH (22) and HTTPS (443) only from the Windows jump host (or admin network)
#  * optional CLIENT_NETS: further test clients / networks with HTTPS only (no SSH), comma-separated
#  * Ports published by Docker are NOT filtered by UFW → additional rules in DOCKER-USER
#
#   sudo JUMP_IP=10.30.50.10 ./deployment/ubuntu/configure-firewall.sh
#   sudo JUMP_IP=10.30.50.10 ADMIN_NET=10.10.5.0/24 ./deployment/ubuntu/configure-firewall.sh
#   sudo JUMP_IP=10.30.50.10 CLIENT_NETS="10.30.60.0/24,10.30.70.15" ./deployment/ubuntu/configure-firewall.sh
#   Run again without CLIENT_NETS to remove the test clients.
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Please run with sudo." >&2; exit 1; }
JUMP_IP="${JUMP_IP:?set JUMP_IP (IP of the Windows jump host)}"
ADMIN_NET="${ADMIN_NET:-}"
HTTPS_PORT="${LAB_HTTPS_PORT:-443}"
CLIENT_NETS="${CLIENT_NETS:-}"
IFS=',' read -r -a CLIENTS <<< "${CLIENT_NETS// /}"
for c in "${CLIENTS[@]}"; do
  [[ "$c" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}(/([0-9]|[12][0-9]|3[0-2]))?$ ]] || { echo "invalid CLIENT_NETS entry: $c" >&2; exit 1; }
  [[ "$c" == "0.0.0.0/0" || "$c" =~ /([0-9]|1[0-5])$ ]] && { echo "CLIENT_NETS entry too broad: $c (at most /16)" >&2; exit 1; }
done

apt-get install -y ufw >/dev/null
ufw --force reset >/dev/null
ufw default deny incoming
ufw default allow outgoing
ufw allow from "$JUMP_IP" to any port 22 proto tcp comment 'SSH from jump host'
[[ -n "$ADMIN_NET" ]] && ufw allow from "$ADMIN_NET" to any port 22 proto tcp comment 'SSH admin network'
ufw allow from "$JUMP_IP" to any port "$HTTPS_PORT" proto tcp comment 'HTTPS from jump host'
for c in "${CLIENTS[@]}"; do
  ufw allow from "$c" to any port "$HTTPS_PORT" proto tcp comment 'HTTPS test clients'
done

# DOCKER-USER: access to published container ports (nginx 8443 in the container) only from the jump host.
AFTER=/etc/ufw/after.rules
sed -i '/# BEGIN PSLAB DOCKER-USER/,/# END PSLAB DOCKER-USER/d' "$AFTER"
ADMIN_RULE=""
[[ -n "$ADMIN_NET" ]] && ADMIN_RULE="-A DOCKER-USER -s $ADMIN_NET -p tcp --dport 8443 -j RETURN"
CLIENT_RULES=""
for c in "${CLIENTS[@]}"; do
  CLIENT_RULES+="-A DOCKER-USER -s $c -p tcp --dport 8443 -j RETURN"$'\n'
done
cat >> "$AFTER" <<RULES
# BEGIN PSLAB DOCKER-USER
*filter
:DOCKER-USER - [0:0]
-F DOCKER-USER
-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
-A DOCKER-USER -s 172.16.0.0/12 -j RETURN
-A DOCKER-USER -s $JUMP_IP -p tcp --dport 8443 -j RETURN
$ADMIN_RULE
${CLIENT_RULES}-A DOCKER-USER -i lo -j RETURN
-A DOCKER-USER -p tcp --dport 8443 -j DROP
-A DOCKER-USER -j RETURN
COMMIT
# END PSLAB DOCKER-USER
RULES
ufw --force enable
ufw status verbose
if ((${#CLIENTS[@]})); then
  echo "HTTPS test clients: ${CLIENTS[*]} – the web UIs require the lab login; machine endpoints (mcp., llm., redteam./v1/) use their keys."
fi
echo "After a Docker restart run 'sudo ufw reload' if needed so that DOCKER-USER stays active."
