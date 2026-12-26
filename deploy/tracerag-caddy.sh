#!/usr/bin/env bash
# Ubuntu + systemd. Never edit or reload the blog's Caddy instance.
set -Eeuo pipefail
export PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
cd /
die() { echo "ERROR: $*" >&2; exit 1; }
[[ $EUID == 0 ]] || die 'Run with sudo bash'
ip=${1:?Usage: sudo bash tracerag-caddy.sh PUBLIC_IPV4 [--docker]}
python3 - "$ip" <<'PY'
import ipaddress, sys
i = ipaddress.IPv4Address(sys.argv[1])
if not i.is_global or i.is_multicast or str(i) != sys.argv[1]:
    raise SystemExit("Expected canonical public IPv4")
PY
unit=tracerag-caddy.service
service=/etc/systemd/system/$unit
dir=/etc/tracerag-caddy
cfg=$dir/Caddyfile
marker="# TraceRAG HTTPS $ip"
for file in "$service" "$cfg"; do
    if [[ -e $file ]]; then
        grep -Fxq "$marker" "$file" || die "Refusing to overwrite $file"
    fi
done
request() { curl -sS --noproxy '*' --max-time 10 --connect-timeout 4 "$@"; }
blog() { request -f -H "Host: $ip" http://127.0.0.1/ | sha256sum; }
status() { request -o /dev/null -w '%{http_code}' "$@"; }
before=$(blog) || die 'Cannot verify local blog homepage'
[[ $(request -f http://127.0.0.1:8765/healthz) == ok ]] || die 'Check TraceRAG health'
[[ $(status http://127.0.0.1:8765/mcp) == 401 ]] || die 'MCP must require authentication'
listeners=$(ss -H -ltn 'sport = :8765')
if awk '$4 !~ /^(127[.]0[.]0[.]1|\[::1\]):8765$/ {bad=1} END {exit !bad}' <<< "$listeners"; then
    die 'Bind 8765 to loopback only'
fi
verify() {
    local base="https://$ip" code=000
    local -a flags=(--connect-to "$ip:443:127.0.0.1:443")
    for ((n=0; n<60; n++)); do
        code=$(status "${flags[@]}" "$base/mcp" 2>/dev/null || true)
        [[ $code == 401 ]] && break
        systemctl is-active --quiet "$unit" || break
        sleep 3
    done
    [[ $code == 401 ]] || { echo "TLS/MCP check failed ($code)"; return 1; }
    [[ $(status "${flags[@]}" "$base/healthz") == 404 ]] || return 1
    [[ $(status "${flags[@]}" -H 'Origin: https://invalid.example' "$base/mcp") == 403 ]] || return 1
    [[ $(blog) == "$before" ]] || { echo 'Blog homepage changed'; return 1; }
    openssl s_client -connect 127.0.0.1:443 -noservername </dev/null 2>/dev/null |
        openssl x509 -noout -issuer -dates || return 1
    echo "PASS: blog unchanged, trusted HTTPS, MCP auth and Origin checks. https://$ip/mcp"
}
if systemctl is-active --quiet "$unit"; then
    [[ -f $service && -f $cfg ]] || die "Unknown existing $unit"
    verify
    exit
fi
ports=$(ss -H -ltn 'sport = :443')
[[ -z $ports ]] || die '443 occupied. Existing site left untouched.'
tmp=$(mktemp -d)
trap 'rm -f "$tmp/Caddyfile" "$tmp/unit"; rmdir "$tmp"' EXIT
cat > "$tmp/Caddyfile" <<EOF
$marker
{
    admin off
    auto_https disable_redirects
    default_sni $ip
    servers {
        protocols h1 h2
    }
}
https://$ip {
    tls {
        issuer acme {
            dir https://acme-v02.api.letsencrypt.org/directory
            profile shortlived
            disable_http_challenge
        }
    }
    @foreign {
        header Origin *
        not {
            header Origin https://$ip
            header Origin https://$ip:443
        }
    }
    route {
        respond @foreign 403
        handle /mcp {
            request_body {
                max_size 1MB
            }
            reverse_proxy 127.0.0.1:8765 {
                header_up Host 127.0.0.1:8765
                header_up -Origin
            }
        }
        respond 404
    }
}
EOF
native=$(command -v caddy || true)
image=
if [[ ${2:-} == --docker ]]; then
    docker pull caddy:2.11-alpine
    image=$(docker image inspect -f '{{.Id}}' caddy:2.11-alpine)
elif [[ -z $native ]] || ! systemctl is-active --quiet caddy; then
    mapfile -t containers < <(docker ps --format '{{.ID}} {{.Image}}' | awk '$2 ~ /^(docker.io\/library\/)?caddy(:|@|$)/ {print $1}')
    if [[ ${#containers[@]} == 1 ]]; then
        image=$(docker inspect -f '{{.Image}}' "${containers[0]}")
    fi
fi
if [[ -n $image ]]; then
    [[ $image =~ ^sha256:[a-f0-9]{64}$ ]] || die 'Invalid image ID'
    docker container inspect tracerag-caddy >/dev/null 2>&1 && die 'Container name already used'
    runner=(docker run --rm --network none -v "$tmp/Caddyfile:/etc/caddy/Caddyfile:ro" "$image" caddy)
    validate=/etc/caddy/Caddyfile
    extra="Requires=docker.service
After=docker.service"
    run="ExecStart=/usr/bin/docker run --rm --name tracerag-caddy --network host --cap-drop ALL --cap-add NET_BIND_SERVICE --security-opt no-new-privileges --volume $cfg:/etc/caddy/Caddyfile:ro --volume tracerag-caddy-data:/data $image caddy run --config /etc/caddy/Caddyfile
ExecStop=/usr/bin/docker stop tracerag-caddy"
else
    [[ $native == /usr/bin/caddy || $native == /usr/local/bin/caddy ]] || die 'No suitable Caddy found. Optional fallback: --docker'
    runner=("$native")
    validate=$tmp/Caddyfile
    extra=
    run="DynamicUser=true
StateDirectory=tracerag-caddy
Environment=XDG_DATA_HOME=/var/lib/tracerag-caddy/data XDG_CONFIG_HOME=/var/lib/tracerag-caddy/config
AmbientCapabilities=CAP_NET_BIND_SERVICE
CapabilityBoundingSet=CAP_NET_BIND_SERVICE
ProtectHome=true
ExecStart=$native run --config $cfg"
fi
version=$("${runner[@]}" version)
echo "Caddy $version"
if [[ ! $version =~ ^v2\.([0-9]+)\. ]] || (( BASH_REMATCH[1] < 11 )); then
    die 'Requires Caddy 2.11+. Optional fallback: --docker'
fi
"${runner[@]}" validate --config "$validate"
cat > "$tmp/unit" <<EOF
$marker
[Unit]
Description=TraceRAG HTTPS only
After=network-online.target
Wants=network-online.target
$extra
[Service]
$run
Restart=on-failure
RestartSec=10
[Install]
WantedBy=multi-user.target
EOF
echo "Review https://letsencrypt.org/repository/ before requesting a publicly logged IP certificate."
read -r -p "Accept subscriber terms and start HTTPS for $ip? [yes/no] " answer
[[ $answer == yes ]] || die 'Cancelled'
install -d -m 0755 "$dir"
install -m 0644 "$tmp/Caddyfile" "$cfg"
install -m 0644 "$tmp/unit" "$service"
systemctl daemon-reload
echo 'Waiting for TLS-ALPN-01 validation on TCP 443...'
if systemctl start "$unit" && verify; then
    systemctl enable "$unit"
else
    systemctl stop "$unit"
    journalctl -u "$unit" -n 15 --no-pager
    die 'TraceRAG HTTPS stopped. Blog configuration unchanged.'
fi
