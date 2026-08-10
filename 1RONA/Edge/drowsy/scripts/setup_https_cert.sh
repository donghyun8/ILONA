#!/usr/bin/env bash
set -euo pipefail

PROJECT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CERT_DIR="${ILONA_HTTPS_CERT_DIR:-$PROJECT_ROOT/certs/https}"
PUBLIC_HOST="${1:-${ILONA_HTTPS_PUBLIC_HOST:-70.12.247.84}}"
CA_KEY="$CERT_DIR/ilona-local-ca.key"
CA_CERT="$CERT_DIR/ilona-local-ca.crt"
SERVER_KEY="$CERT_DIR/orin-https.key"
SERVER_CSR="$CERT_DIR/orin-https.csr"
SERVER_CERT="$CERT_DIR/orin-https.crt"

if [[ ! "$PUBLIC_HOST" =~ ^[A-Za-z0-9.-]+$ ]]; then
  echo "invalid HTTPS public host: $PUBLIC_HOST" >&2
  exit 2
fi

# The phone pins this CA, so a wrong SAN blocks the app outright. Orin moves
# between the venue Wi-Fi and a phone hotspot, and a hotspot hands out a
# different subnet, so cover every address Orin can answer on:
#   - the requested public host
#   - every IPv4 currently bound to an interface
#   - the deterministic hotspot ranges (iOS 172.20.10.x, Android 192.168.43.x)
# ILONA_HTTPS_EXTRA_HOSTS adds more, space or comma separated.
declare -a SAN_IPS=("$PUBLIC_HOST" "127.0.0.1")

while read -r addr; do
  [[ -n "$addr" ]] && SAN_IPS+=("$addr")
done < <(hostname -I 2>/dev/null | tr ' ' '\n' | grep -E '^[0-9.]+$' || true)

if [[ "${ILONA_HTTPS_INCLUDE_HOTSPOT_RANGES:-1}" == "1" ]]; then
  for n in $(seq 2 14); do SAN_IPS+=("172.20.10.$n"); done
  for n in $(seq 2 20); do SAN_IPS+=("192.168.43.$n"); done
fi

for extra in ${ILONA_HTTPS_EXTRA_HOSTS:-}; do
  extra="${extra//,/ }"
  [[ -n "$extra" ]] && SAN_IPS+=($extra)
done

# Deduplicate while keeping the public host first.
declare -a UNIQUE_IPS=()
for ip in "${SAN_IPS[@]}"; do
  [[ "$ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || continue
  seen=0
  for kept in ${UNIQUE_IPS[@]+"${UNIQUE_IPS[@]}"}; do
    [[ "$kept" == "$ip" ]] && seen=1 && break
  done
  [[ "$seen" -eq 0 ]] && UNIQUE_IPS+=("$ip")
done

SAN="DNS:localhost,DNS:orin.local"
for ip in "${UNIQUE_IPS[@]}"; do
  SAN="$SAN,IP:$ip"
done

mkdir -p "$CERT_DIR"
chmod 700 "$CERT_DIR"
umask 077

# This Jetson has no working RTC battery: it boots at 1970 and the clock is set
# by hand afterwards, so it can land *before* a certificate that was issued on a
# later reading. TLS then rejects it as "certificate is not yet valid" and the
# phone cannot connect at all. Treat a future notBefore as a reason to reissue.
cert_is_already_valid_now() {
  local start_date start_epoch now_epoch
  start_date="$(openssl x509 -in "$SERVER_CERT" -noout -startdate 2>/dev/null \
    | cut -d= -f2)"
  [[ -n "$start_date" ]] || return 1
  start_epoch="$(date -d "$start_date" +%s 2>/dev/null || echo "")"
  [[ -n "$start_epoch" ]] || return 1
  now_epoch="$(date +%s)"
  # 60s of slack so a mid-issue clock tick does not force a pointless reissue.
  (( start_epoch <= now_epoch + 60 ))
}

cert_covers_required_hosts() {
  local text
  text="$(openssl x509 -in "$SERVER_CERT" -noout -text 2>/dev/null || true)"
  [[ -n "$text" ]] || return 1
  local ip
  # Only the addresses Orin can actually answer on must be present. The
  # pre-seeded hotspot ranges are best effort and never force a reissue.
  for ip in "$PUBLIC_HOST" $(hostname -I 2>/dev/null || true); do
    [[ "$ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || continue
    grep -q "IP Address:$ip\b" <<<"$text" || return 1
  done
  return 0
}

if [[ -s "$SERVER_CERT" && -s "$SERVER_KEY" && -s "$CA_CERT" ]] \
  && openssl x509 -checkend 604800 -noout -in "$SERVER_CERT" \
  && cert_is_already_valid_now \
  && cert_covers_required_hosts; then
  echo "HTTPS certificate already valid: $SERVER_CERT"
  exit 0
fi

if [[ -s "$SERVER_CERT" ]]; then
  if ! cert_is_already_valid_now; then
    echo "reissuing HTTPS certificate: system clock is behind its notBefore" >&2
    echo "  clock=$(date -Is)  notBefore=$(openssl x509 -in "$SERVER_CERT" \
      -noout -startdate | cut -d= -f2)" >&2
    echo "  fix the clock too: sudo timedatectl set-ntp true" >&2
  elif ! cert_covers_required_hosts; then
    echo "reissuing HTTPS certificate: current address is not in the existing SAN"
  fi
fi

CA_CREATED=0
if [[ ! -s "$CA_KEY" || ! -s "$CA_CERT" ]]; then
  CA_CREATED=1
  openssl genrsa -out "$CA_KEY" 3072
  openssl req -x509 -new -sha256 \
    -key "$CA_KEY" \
    -days 3650 \
    -subj "/CN=ILONA Orin Local CA/O=ILONA Demo" \
    -addext "basicConstraints=critical,CA:TRUE,pathlen:0" \
    -addext "keyUsage=critical,keyCertSign,cRLSign" \
    -out "$CA_CERT"
fi

# The CA is untouched here, so a reissued server certificate keeps working with
# the CA the phone already trusts. Only reinstall the CA if this file changes.
openssl genrsa -out "$SERVER_KEY" 2048
openssl req -new -sha256 \
  -key "$SERVER_KEY" \
  -subj "/CN=$PUBLIC_HOST/O=ILONA Orin" \
  -addext "subjectAltName=$SAN" \
  -addext "extendedKeyUsage=serverAuth" \
  -out "$SERVER_CSR"
openssl x509 -req -sha256 \
  -in "$SERVER_CSR" \
  -CA "$CA_CERT" \
  -CAkey "$CA_KEY" \
  -CAcreateserial \
  -days 365 \
  -copy_extensions copy \
  -out "$SERVER_CERT"

chmod 600 "$CA_KEY" "$SERVER_KEY"
chmod 644 "$CA_CERT" "$SERVER_CERT"
# Say plainly whether the phone has to reinstall anything. Only a new CA does.
if [[ "$CA_CREATED" -eq 1 ]]; then
  echo "created CA certificate: $CA_CERT  ** reinstall this on the phone **"
else
  echo "reused CA certificate: $CA_CERT  (no phone reinstall needed)"
fi
echo "issued HTTPS certificate: $SERVER_CERT"
echo "SAN: $SAN"
