#!/bin/sh
# Runs at container start (the nginx image runs every script in /docker-entrypoint.d/).
# Configures the FastAPI upstream and selects the site for this deployment.
set -eu

backend_upstream=${BACKEND_UPSTREAM-api:8000}
if ! printf '%s\n' "$backend_upstream" | awk 'NR != 1 || $0 !~ /^[A-Za-z0-9_][A-Za-z0-9_.-]*:[0-9]+$/ { exit 1 }'; then
    echo "$0: BACKEND_UPSTREAM must be a hostname or IPv4 address followed by :port" >&2
    exit 1
fi

{
    printf 'upstream warmline_api {\n'
    case ${backend_upstream%:*} in
        *[!0-9.]*)
            # Refresh Docker service addresses after a container is recreated.
            printf '    zone warmline_api 64k;\n    resolver 127.0.0.11 valid=10s ipv6=off;\n'
            printf '    server %s resolve;\n' "$backend_upstream"
            ;;
        *)
            # A literal IPv4 address reaches the backend without a DNS lookup.
            printf '    server %s;\n' "$backend_upstream"
            ;;
    esac
    printf '}\n'
} > /etc/nginx/conf.d/10-upstream.conf

CERTS=/etc/nginx/certs
case ${WARMLINE_TLS_TERMINATION-auto} in
    external)
        cp /etc/nginx/warmline/site-http-external.conf /etc/nginx/conf.d/default.conf
        echo "$0: using the HTTP site config for external TLS termination"
        ;;
    auto)
        if [ -r "$CERTS/fullchain.pem" ] && [ -r "$CERTS/privkey.pem" ]; then
            cp /etc/nginx/warmline/site-https.conf /etc/nginx/conf.d/default.conf
            echo "$0: certificate found, using the HTTPS site config"
        else
            cp /etc/nginx/warmline/site-http-only.conf /etc/nginx/conf.d/default.conf
            echo "$0: no readable certificate in $CERTS, using the HTTP-only bootstrap config"
        fi
        ;;
    *)
        echo "$0: WARMLINE_TLS_TERMINATION must be auto or external" >&2
        exit 1
        ;;
esac
