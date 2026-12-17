#!/bin/sh
set -eu

name=persyrutas-univers-http-check
base=http://127.0.0.1:8002
admin_cookie=/tmp/persyrutas-admin-cookie.txt
univers_cookie=/tmp/persyrutas-univers-cookie.txt
normal_cookie=/tmp/persyrutas-normal-cookie.txt
data_dir=/tmp/persyrutas-univers-http-data

cleanup() {
  sudo docker rm -f "$name" >/dev/null 2>&1 || true
  rm -f "$admin_cookie" "$univers_cookie" "$normal_cookie"
  sudo rm -rf "$data_dir"
}
trap cleanup EXIT
cleanup
mkdir -p "$data_dir"
chmod 777 "$data_dir"

sudo docker run --rm \
  -e PYTHONPATH=/srv/persyrutas \
  -e PERSY_AUTH_ENABLED=false \
  -e PERSY_DB_PATH=/data/http-test.db \
  -e PERSY_PDF_INBOX_DIR=/tmp/pdf_inbox \
  -e PERSY_PDF_PROCESSED_DIR=/tmp/pdf_processed \
  -e PERSY_PDF_ERROR_DIR=/tmp/pdf_error \
  -v "$data_dir:/data" \
  -v /tmp/seed_univers_http_test.py:/tmp/seed_univers_http_test.py:ro \
  persyrutas-univers-check python /tmp/seed_univers_http_test.py

sudo docker run -d --name "$name" -p 127.0.0.1:8002:8000 \
  -e PERSY_APP_ENV=test \
  -e PERSY_AUTH_ENABLED=true \
  -e PERSY_AUTH_USERNAME=test-admin \
  -e PERSY_AUTH_PASSWORD=test-password \
  -e PERSY_SESSION_SECRET=12345678901234567890123456789012 \
  -e PERSY_DB_PATH=/data/http-test.db \
  -e PERSY_PDF_INBOX_DIR=/tmp/pdf_inbox \
  -e PERSY_PDF_PROCESSED_DIR=/tmp/pdf_processed \
  -e PERSY_PDF_ERROR_DIR=/tmp/pdf_error \
  -v "$data_dir:/data" \
  persyrutas-univers-check >/dev/null

i=0
until curl -fsS "$base/health" >/dev/null; do
  i=$((i + 1)); [ "$i" -lt 20 ] || exit 1; sleep 1
done

[ "$(curl -sS -o /dev/null -w '%{http_code}' -c "$admin_cookie" -d 'username=test-admin&password=test-password' "$base/login")" = 303 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$admin_cookie" -d 'username=univers-test&display_name=Univers&password=univers-pass&role=univers' "$base/admin/users")" = 303 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$admin_cookie" -d 'username=normal-test&display_name=Normal&password=normal-pass&role=user' "$base/admin/users")" = 303 ]

[ "$(curl -sS -o /dev/null -w '%{http_code}' -c "$univers_cookie" -d 'username=univers-test&password=univers-pass' "$base/login")" = 303 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$univers_cookie" "$base/univers")" = 200 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}:%{redirect_url}' -b "$univers_cookie" "$base/orders")" = "303:$base/univers" ]
[ "$(curl -sS -o /dev/null -w '%{http_code}:%{redirect_url}' -b "$univers_cookie" "$base/processed")" = "303:$base/univers" ]

[ "$(curl -sS -o /dev/null -w '%{http_code}' -c "$normal_cookie" -d 'username=normal-test&password=normal-pass' "$base/login")" = 303 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$normal_cookie" "$base/processed")" = 403 ]

[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$admin_cookie" -X POST "$base/admin/users/univers-test/toggle")" = 303 ]
[ "$(curl -sS -o /dev/null -w '%{http_code}' -b "$univers_cookie" "$base/univers")" = 303 ]

echo UNIVERS_HTTP_OK
