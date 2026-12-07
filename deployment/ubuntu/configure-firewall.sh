#!/usr/bin/env bash
# Default-deny firewall for the Ubuntu Docker host.
#  * SSH (22) and HTTPS (443) only from the Windows jump host (or admin network)
#  * optional WAF_IP: the Sophos WAF that publishes the browser UIs – HTTPS only, single address
#  * Ports published by Docker are NOT filtered by UFW → additional rules in DOCKER-USER
#
#   sudo JUMP_IP=10.30.50.10 ./deployment/ubuntu/configure-firewall.sh
#   sudo JUMP_IP=10.30.50.10 ADMIN_NET=10.10.5.0/24 ./deployment/ubuntu/configure-firewall.sh
#   sudo JUMP_IP=10.30.50.10 WAF_IP=10.50.50.1 ./deployment/ubuntu/configure-firewall.sh
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Please run with sudo." >&2; exit 1; }
JUMP_IP="${JUMP_IP:?set JUMP_IP (IP of the Windows jump host)}"
ADMIN_NET="${ADMIN_NET:-}"
HTTPS_PORT="${LAB_HTTPS_PORT:-443}"
WAF_IP="${WAF_IP:-}"
if [[ -n "$WAF_IP" && ! "$WAF_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]]; then
  echo "WAF_IP must be a single IPv4 address: $WAF_IP" >&2; exit 1
fi

apt-get install -y ufw >/dev/null
ufw --force reset >/dev/null
ufw default deny incoming
ufw default allow outgoing
ufw allow from "$JUMP_IP" to any port 22 proto tcp comment 'SSH from jump host'
[[ -n "$ADMIN_NET" ]] && ufw allow from "$ADMIN_NET" to any port 22 proto tcp comment 'SSH admin network'
ufw allow from "$JUMP_IP" to any port "$HTTPS_PORT" proto tcp comment 'HTTPS from jump host'
[[ -n "$WAF_IP" ]] && ufw allow from "$WAF_IP" to any port "$HTTPS_PORT" proto tcp comment 'HTTPS from the Sophos WAF'

# DOCKER-USER: access to published container ports (nginx 8443 in the container) only from the jump host.
AFTER=/etc/ufw/after.rules
sed -i '/# BEGIN PSLAB DOCKER-USER/,/# END PSLAB DOCKER-USER/d' "$AFTER"
ADMIN_RULE=""
[[ -n "$ADMIN_NET" ]] && ADMIN_RULE="-A DOCKER-USER -s $ADMIN_NET -p tcp --dport 8443 -j RETURN"
WAF_RULE=""
[[ -n "$WAF_IP" ]] && WAF_RULE="-A DOCKER-USER -s $WAF_IP -p tcp --dport 8443 -j RETURN"
cat >> "$AFTER" <<RULES
# BEGIN PSLAB DOCKER-USER
*filter
:DOCKER-USER - [0:0]
-F DOCKER-USER
-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
-A DOCKER-USER -s 172.16.0.0/12 -j RETURN
-A DOCKER-USER -s $JUMP_IP -p tcp --dport 8443 -j RETURN
$ADMIN_RULE
$WAF_RULE
-A DOCKER-USER -i lo -j RETURN
-A DOCKER-USER -p tcp --dport 8443 -j DROP
-A DOCKER-USER -j RETURN
COMMIT
# END PSLAB DOCKER-USER
RULES
ufw --force enable
ufw status verbose
echo "After a Docker restart run 'sudo ufw reload' if needed so that DOCKER-USER stays active."
