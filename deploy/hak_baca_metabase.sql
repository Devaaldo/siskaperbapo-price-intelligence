-- Jalankan sekali setelah pg_restore, sebagai POSTGRES_USER (pemilik tabel).
-- default privileges: tabel yang nanti dibuat ulang pipeline tetap bisa dibaca Metabase.
grant usage on schema siskaperbapo, analytics to metabase_ro;
grant select on all tables in schema siskaperbapo, analytics to metabase_ro;
alter default privileges in schema siskaperbapo, analytics grant select on tables to metabase_ro;
