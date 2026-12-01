#!/bin/sh
# 시험용 PostgreSQL 서비스 컨테이너 안에 pgvector 를 고정판으로 설치한다(CI test · image 두 job 공용).
#   사용: sh .github/scripts/install_pgvector.sh <컨테이너 ID 또는 이름>
# - 컨테이너 이미지(postgres:16.15@sha256:9e2c…)와 등록된 PGDG 저장소만 쓴다. 저장소 · 키를 추가하지 않는다.
# - 모의 설치에서 이 패키지 1개 신규 · 업그레이드 0 · 제거 0 이 아니면 설치하지 않고 실패한다.
# - 지정 판이 저장소에 없으면 실패한다(다른 판으로 대체하지 않는다).
# - 이 판은 시험 기준일 뿐이다. dev · 운영 RDS 에서 쓸 수 있는 판이라는 뜻이 아니다.
set -eu
C="${1:?컨테이너를 지정하라}"

PKG=postgresql-16-pgvector
VER=0.8.7-1.pgdg13+1
DEB_SHA256=a7f7adc8aa80b77e8d63627fdb05c9e725ba64d51935e23fc8785333fc6aa586
PG_VER=16.15-1.pgdg13+2
EXT_VER=0.8.7

docker exec -i -e PKG="$PKG" -e VER="$VER" -e DEB_SHA256="$DEB_SHA256" \
  -e PG_VER="$PG_VER" -e EXT_VER="$EXT_VER" "$C" sh -s <<'EOF'
set -eu
export DEBIAN_FRONTEND=noninteractive
pkgver() { dpkg-query -W -f='${Version}' "$1"; }

test "$(pkgver postgresql-16)" = "$PG_VER" || { echo "서버 판이 다르다: $(pkgver postgresql-16)"; exit 1; }
CLIENT_BEFORE="$(pkgver postgresql-client-16)"

apt-get update -q >/dev/null
plan="$(apt-get install -s --no-install-recommends "$PKG=$VER")"
printf '%s\n' "$plan" | grep -E '^(Inst|Remv) |upgraded,' || true
test "$(printf '%s\n' "$plan" | grep -c '^Inst ')" = 1 || { echo "설치 대상이 1개가 아니다"; exit 1; }
printf '%s\n' "$plan" | grep -q "^Inst $PKG ($VER " || { echo "지정 판이 아니다"; exit 1; }
if printf '%s\n' "$plan" | grep -q '^Remv '; then echo "제거 대상이 있다"; exit 1; fi
printf '%s\n' "$plan" | grep -q '^0 upgraded, 1 newly installed, 0 to remove' || { echo "업그레이드 · 제거가 섞였다"; exit 1; }

cd /tmp
apt-get download -q "$PKG=$VER" >/dev/null
DEB="${PKG}_${VER}_amd64.deb"
echo "$DEB_SHA256  $DEB" | sha256sum -c -
dpkg -i "$DEB" >/dev/null
rm -f "$DEB"

test "$(pkgver "$PKG")" = "$VER"
test "$(pkgver postgresql-16)" = "$PG_VER" || { echo "서버 판이 바뀌었다"; exit 1; }
test "$(pkgver postgresql-client-16)" = "$CLIENT_BEFORE" || { echo "클라이언트 판이 바뀌었다"; exit 1; }

psql -v ON_ERROR_STOP=1 -qAt -U postgres -c 'CREATE DATABASE px_vector_install_check'
got="$(psql -v ON_ERROR_STOP=1 -qAt -U postgres -d px_vector_install_check \
  -c 'CREATE EXTENSION vector' -c "SELECT extversion FROM pg_extension WHERE extname = 'vector'")"
psql -v ON_ERROR_STOP=1 -qAt -U postgres -c 'DROP DATABASE px_vector_install_check'
test "$got" = "$EXT_VER" || { echo "확장 판이 다르다: $got"; exit 1; }
echo "postgresql-16 $(pkgver postgresql-16) · $PKG $(pkgver "$PKG") · vector $got"
EOF
