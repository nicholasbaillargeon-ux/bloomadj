#!/usr/bin/env bash
# Put the terminal behind Caddy with TLS and a password, on port 8150.
#   ./deploy/caddy.sh terminal.example.lan /etc/caddy/certs/fullchain.pem /etc/caddy/certs/privkey.pem
# The first run makes a login and keeps it in .login (mode 600, never committed). Delete that file to get a new one.
set -euo pipefail
cd "$(dirname "$0")/.."
HOST=${1:?host name on the certificate} CERT=${2:?certificate} KEY=${3:?private key}
if [ ! -s .login ]; then
  (umask 077; printf 'user=%s\npassword=%s\n' "${BA_LOGIN_USER:-trader}" "$(python3 -c 'import secrets; print("-".join(secrets.token_hex(3) for _ in range(4)))')" > .login)
fi
NAME=$(sed -n 's/^user=//p' .login)
HASH=$(sed -n 's/^password=//p' .login | caddy hash-password)        # from stdin, so it never shows in ps
sudo install -d -o root -g caddy -m 750 /etc/caddy/sites              # Caddy skips a folder it cannot read without an error
sudo tee /etc/caddy/sites/bloomadj.caddy >/dev/null <<C
https://$HOST:8150 {
	tls $CERT $KEY
	basic_auth {
		$NAME $HASH
	}
	header Strict-Transport-Security "max-age=31536000"
	reverse_proxy 127.0.0.1:8151
}
C
sudo chown root:caddy /etc/caddy/sites/bloomadj.caddy && sudo chmod 640 /etc/caddy/sites/bloomadj.caddy
if ! sudo grep -q '^import sites/\*\.caddy' /etc/caddy/Caddyfile; then
  sudo cp -p /etc/caddy/Caddyfile "/etc/caddy/Caddyfile.bak-$(date +%Y%m%d%H%M%S)"
  printf '\nimport sites/*.caddy\n' | sudo tee -a /etc/caddy/Caddyfile >/dev/null
fi
sudo -u caddy caddy validate --adapter caddyfile --config /etc/caddy/Caddyfile >/dev/null 2>&1 || { echo "Caddy refuses the configuration; nothing was reloaded" >&2; exit 1; }
sudo systemctl reload caddy
for _ in $(seq 10); do
  CODE=$(curl -s -o /dev/null -w '%{http_code}' "https://$HOST:8150/" || true)
  [ "$CODE" = 401 ] && break; sleep 1
done
[ "$CODE" = 401 ] || { echo "Expected a login prompt on https://$HOST:8150 and got $CODE" >&2; exit 1; }
echo "https://$HOST:8150 is up; the login is in $PWD/.login"
