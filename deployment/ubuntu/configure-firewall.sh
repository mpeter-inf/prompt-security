#!/usr/bin/env bash
# Default-deny firewall for the Ubuntu Docker host.
#  * Access is controlled by the ZTNA in front of the host: by default SSH (22) and HTTPS (443)
#    are open to any source address. Optional: restrict to the ZTNA connector / a network (ADMIN_NET).
#  * Ports published by Docker are NOT filtered by UFW → additional rules in DOCKER-USER
#
#   sudo ./deployment/ubuntu/configure-firewall.sh                          # ZTNA: no source restriction
#   sudo ADMIN_NET=10.10.5.0/24 ./deployment/ubuntu/configure-firewall.sh   # optional: only from this net/IP
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Please run with sudo." >&2; exit 1; }
ADMIN_NET="${ADMIN_NET:-}"
HTTPS_PORT="${LAB_HTTPS_PORT:-443}"

apt-get install -y ufw >/dev/null
ufw --force reset >/dev/null
ufw default deny incoming
ufw default allow outgoing
if [[ -n "$ADMIN_NET" ]]; then
  ufw allow from "$ADMIN_NET" to any port 22 proto tcp comment 'SSH admin network'
  ufw allow from "$ADMIN_NET" to any port "$HTTPS_PORT" proto tcp comment 'HTTPS admin network'
else
  ufw allow 22/tcp comment 'SSH (access controlled by ZTNA)'
  ufw allow "$HTTPS_PORT"/tcp comment 'HTTPS (access controlled by ZTNA)'
fi

# DOCKER-USER: access to published container ports (nginx 8443 in the container) only from ADMIN_NET if set, otherwise open (ZTNA).
AFTER=/etc/ufw/after.rules
sed -i '/# BEGIN PSLAB DOCKER-USER/,/# END PSLAB DOCKER-USER/d' "$AFTER"
ADMIN_RULE=""
DROP_RULE=""
if [[ -n "$ADMIN_NET" ]]; then
  ADMIN_RULE="-A DOCKER-USER -s $ADMIN_NET -p tcp --dport 8443 -j RETURN"
  DROP_RULE="-A DOCKER-USER -p tcp --dport 8443 -j DROP"
fi
cat >> "$AFTER" <<RULES
# BEGIN PSLAB DOCKER-USER
*filter
:DOCKER-USER - [0:0]
-F DOCKER-USER
-A DOCKER-USER -m conntrack --ctstate RELATED,ESTABLISHED -j RETURN
-A DOCKER-USER -s 172.16.0.0/12 -j RETURN
$ADMIN_RULE
-A DOCKER-USER -i lo -j RETURN
$DROP_RULE
-A DOCKER-USER -j RETURN
COMMIT
# END PSLAB DOCKER-USER
RULES
ufw --force enable
ufw status verbose
echo "After a Docker restart run 'sudo ufw reload' if needed so that DOCKER-USER stays active."
