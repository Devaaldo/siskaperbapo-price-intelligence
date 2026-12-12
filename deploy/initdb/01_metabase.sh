#!/bin/sh
# Hanya jalan sekali, saat volume pgdata masih kosong.
# - database "metabase" untuk data aplikasi Metabase
# - role metabase_ro: koneksi data di Metabase cukup baca, jadi akun admin Metabase yang bocor
#   tidak bisa mengubah tabel. Hak SELECT diberikan setelah restore (hak_baca_metabase.sql).
set -e
psql -v ON_ERROR_STOP=1 -v pw="$METABASE_RO_PASSWORD" --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'EOSQL'
create database metabase;
create role metabase_ro login password :'pw';
EOSQL
