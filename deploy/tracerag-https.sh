#!/usr/bin/env bash
# Ubuntu 24.04. Expose only the existing local MCP endpoint. No Docker changes.
set -Eeuo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[[ $EUID == 0 ]] || die 'Run: sudo bash tracerag-https.sh YOUR_PUBLIC_IPV4'
cd /
ip=${1:?Usage: sudo bash tracerag-https.sh PUBLIC_IPV4}
python3 - "$ip" <<'PY'
import ipaddress,sys
ip=ipaddress.IPv4Address(sys.argv[1])
if not ip.is_global or ip.is_multicast:
    raise SystemExit("Provide the ECS public IPv4 address")
PY
[[ -f /etc/debian_version && -d /run/systemd/system ]] || die 'Requires Ubuntu/Debian with systemd'
site=/etc/nginx/conf.d/tracerag-ip.conf
state=/etc/tracerag-https
web=/var/www/tracerag-acme
venv=/opt/tracerag-certbot
cert=$state/letsencrypt/live/tracerag-ip
marker="# Managed by tracerag-https.sh for $ip"
if [[ -e $site ]]; then
    grep -Fxq "$marker" "$site" || die 'Existing Nginx site differs. No overwrite.'
elif [[ -n $(ss -H -ltn '( sport = :443 )') ]]; then
    die 'Port 443 is in use. Check sudo ss -ltnp before integrating with an existing site.'
fi
if [[ -n $(ss -H -ltn '( sport = :80 )') ]] && ! systemctl is-active --quiet nginx; then
    die 'Port 80 is used by another service. Do not stop it blindly.'
fi
if [[ -f $state/address && $(cat "$state/address") != "$ip" ]]; then
    die 'This deployment is configured for a different IP.'
fi
if ss -H -ltn '( sport = :8765 )' | awk '$4 !~ /^(127[.]0[.]0[.]1|\[::1\]):8765$/ { bad=1 } END { exit !bad }'; then
    die 'Bind port 8765 to loopback only before continuing.'
fi
if ! command -v curl >/dev/null; then
    apt-get -o Acquire::Retries=3 update
    apt-get install -y --no-remove curl
fi
localcurl() { curl --noproxy '*' --connect-timeout 5 --max-time 20 -sS "$@"; }
[[ $(localcurl -f http://127.0.0.1:8765/healthz) == ok ]] || die 'TraceRAG is not healthy on 127.0.0.1:8765'
[[ $(localcurl -o /dev/null -w '%{http_code}' http://127.0.0.1:8765/mcp) == 401 ]] || die 'Expected MCP to require a bearer token'
printf 'IP: %s. HTTP-01 needs port 80 for issuance and renewal. HTTPS uses 443.\n' "$ip"
if [[ ! -f $state/letsencrypt/renewal/tracerag-ip.conf ]]; then
    echo "Review the Let's Encrypt Subscriber Agreement at https://letsencrypt.org/repository/"
    read -r -p "Request a publicly logged certificate for $ip and agree to these terms? [yes/no] " answer
    [[ $answer == yes ]] || die 'Cancelled before installation.'
fi
install -d -m 0700 "$state" "$state/letsencrypt" "$state/work" "$state/log"
printf '%s\n' "$ip" > "$state/address"
fresh=no
if ! command -v nginx >/dev/null; then fresh=yes; fi
if [[ ! -x $venv/bin/certbot ]] || ! command -v nginx >/dev/null; then
    apt-get -o Acquire::Retries=3 update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-remove nginx python3-venv ca-certificates curl openssl
fi
if [[ $fresh == yes && -L /etc/nginx/sites-enabled/default && $(readlink -f /etc/nginx/sites-enabled/default) == /etc/nginx/sites-available/default ]]; then
    mv -n /etc/nginx/sites-enabled/default /etc/nginx/default.before-tracerag
fi
if [[ ! -x $venv/bin/certbot ]]; then
    python3 -m venv "$venv"
    "$venv/bin/python" -m pip install --disable-pip-version-check --index-url https://mirrors.aliyun.com/pypi/simple/ --timeout 90 --retries 3 'certbot>=5.4,<6'
fi
cb=("$venv/bin/certbot" --config-dir "$state/letsencrypt" --work-dir "$state/work" --logs-dir "$state/log")
"$venv/bin/certbot" --version
install -d -m 0755 "$web" "$web/.well-known" "$web/.well-known/acme-challenge"
work=$(mktemp -d)
trap 'rm -f "$work/next" "$work/prev" "$work/http"; rmdir "$work"' EXIT
apply_site() {
    if [[ -f $site ]]; then cp "$site" "$work/prev"; fi
    install -m 0644 "$work/next" "$site"
    if ! nginx -t || ! systemctl enable --now nginx || ! systemctl reload nginx; then
        if [[ -f $work/prev ]]; then
            install -m 0644 "$work/prev" "$site"
        else
            rm -f "$site"
        fi
        die 'Nginx configuration rejected. Check sudo nginx -t.'
    fi
}
cat > "$work/http" <<EOF
$marker
server {
    listen 80;
    server_name $ip;
    access_log off;
    location ^~ /.well-known/acme-challenge/ {
        root $web;
        default_type text/plain;
        try_files \$uri =404;
    }
    location / { return 404; }
}
EOF
if [[ ! -e $site ]]; then
    cp "$work/http" "$work/next"
    apply_site
else
    nginx -t
    systemctl enable --now nginx
fi
echo 'Checking the HTTP challenge location...'
sleep 1
probe=$(openssl rand -hex 16)
printf '%s' "$probe" > "$web/.well-known/acme-challenge/$probe"
chmod 0644 "$web/.well-known/acme-challenge/$probe"
reply=$(localcurl -H "Host: $ip" "http://127.0.0.1/.well-known/acme-challenge/$probe" || true)
rm -f "$web/.well-known/acme-challenge/$probe"
[[ $reply == "$probe" ]] || die 'HTTP challenge check failed. Check port 80 / Nginx configuration.'
issue=(certonly --non-interactive --agree-tos --register-unsafely-without-email --webroot -w "$web" --cert-name tracerag-ip --ip-address "$ip" --preferred-profile shortlived)
if [[ ! -s $cert/fullchain.pem ]]; then
    echo 'Testing validation with the staging CA...'
    "${cb[@]}" "${issue[@]}" --dry-run
    echo 'Requesting the trusted IP certificate...'
    "${cb[@]}" "${issue[@]}"
fi
openssl x509 -in "$cert/fullchain.pem" -noout -checkip "$ip" -dates
escaped=$(printf '%s' "$ip" | sed 's/[.]/[.]/g')
cat "$work/http" > "$work/next"
cat >> "$work/next" <<EOF
limit_req_zone \$binary_remote_addr zone=tracerag_ip:10m rate=10r/s;
server {
    listen 443 ssl default_server;
    server_name $ip;
    ssl_certificate $cert/fullchain.pem;
    ssl_certificate_key $cert/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    access_log off;
    client_max_body_size 1m;
    if (\$http_host !~ "^$escaped(:443)?$") { return 421; }
    if (\$http_origin !~ "^(https://$escaped(:443)?)?$") { return 403; }
    location = /mcp {
        limit_req zone=tracerag_ip burst=30 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host 127.0.0.1:8765;
        # Only same-origin or absent Origin reaches the local listener.
        proxy_set_header Origin "";
        proxy_set_header Authorization \$http_authorization;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_read_timeout 120s;
    }
    location / { return 404; }
}
EOF
apply_site
cat > "$state/reload" <<'EOF'
#!/bin/sh
set -eu
/usr/sbin/nginx -t
/usr/bin/systemctl reload nginx
EOF
chmod 0700 "$state/reload"
cat > /etc/systemd/system/tracerag-renew.service <<EOF
[Unit]
Description=Renew TraceRAG IP certificate and reload Nginx
After=network-online.target nginx.service
Wants=network-online.target
[Service]
Type=oneshot
ExecStart=$venv/bin/certbot renew --config-dir $state/letsencrypt --work-dir $state/work --logs-dir $state/log --cert-name tracerag-ip --non-interactive --no-random-sleep-on-renew --deploy-hook $state/reload
EOF
cat > /etc/systemd/system/tracerag-renew.timer <<'EOF'
[Unit]
Description=Check TraceRAG IP certificate every six hours
[Timer]
OnCalendar=*-*-* 00,06,12,18:00:00
RandomizedDelaySec=15min
Persistent=true
[Install]
WantedBy=timers.target
EOF
systemctl daemon-reload
systemctl enable --now tracerag-renew.timer
systemctl start tracerag-renew.service
systemctl list-timers --all tracerag-renew.timer --no-pager
check() {
    local code
    code=$(localcurl --connect-to "$ip:443:127.0.0.1:443" -o /dev/null -w '%{http_code}' "https://$ip$1" "${@:3}")
    [[ $code == "$2" ]] || die "Expected $2 for $1, received $code."
}
sleep 1
check /mcp 401
check /healthz 404
check /mcp 403 -H 'Origin: https://invalid.example'
echo 'Testing renewal and the deploy hook...'
"${cb[@]}" renew --cert-name tracerag-ip --non-interactive --no-random-sleep-on-renew --dry-run --deploy-hook "$state/reload" --run-deploy-hooks
check /mcp 401
echo "PASS: TLS, authentication, origin check, renewal test. Now test https://$ip/mcp from the client."
