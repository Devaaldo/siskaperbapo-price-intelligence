# Deploy ke VM Oracle Always Free

Satu VM Ampere A1 (gratis selamanya: 2 OCPU, 12 GB RAM, 200 GB disk) menjalankan Postgres, Metabase,
FastAPI, dan Caddy (HTTPS otomatis). Frontend React di Cloudflare Pages (gratis). Domain dari DuckDNS (gratis).

```
browser ──https──> Cloudflare Pages (web/)            pantau-harga.pages.dev
   │
   ├──https──> Caddy ──> api:8000 (FastAPI)          <nama>.duckdns.org
   └──https──> Caddy ──> metabase:3000               mb.<nama>.duckdns.org
                              │
                         db:5432 (Postgres 18, tidak dibuka ke internet)
```

Perkiraan waktu: 1,5 sampai 2 jam, sebagian besar menunggu (pendaftaran Oracle, upload dump, sertifikat).

## 0. Yang perlu disiapkan

- Kartu debit/kredit untuk verifikasi Oracle (tidak ditagih selama tetap di Always Free).
- Akun GitHub (repo private ini) dan akun Cloudflare.
- Google AI Studio API key untuk Gemma 4 (yang sama dengan `.env` lokal).

## 1. VM di Oracle Cloud

1. Daftar di https://signup.cloud.oracle.com. Pilih *home region* yang dekat, mis. **Singapore** atau **Jakarta**
   (region tidak bisa diganti setelahnya, dan A1 hanya gratis di home region).
2. *Compute > Instances > Create instance*:
   - Image: **Canonical Ubuntu 24.04** (versi aarch64 terpilih otomatis untuk A1).
   - Shape: **Ampere > VM.Standard.A1.Flex**, 2 OCPU, 12 GB.
   - Networking: biarkan VCN baru dibuat, centang *Assign a public IPv4 address*.
   - SSH keys: *Generate a key pair*, unduh kunci privatnya (simpan, jangan di-commit).
   - Boot volume: 100 GB cukup.
   - Kalau muncul **"Out of capacity"**: coba *availability domain* lain, atau coba lagi beberapa jam kemudian.
     Ini sering terjadi di A1 dan bukan salah konfigurasi.
3. *Networking > Virtual cloud networks > (VCN) > Security Lists > Default*: tambah **Ingress rule**
   source `0.0.0.0/0`, TCP, port **80** dan **443**. Port 22 sudah terbuka.
4. Catat IP publik VM.

Supaya VM tidak diambil kembali Oracle karena dianggap menganggur (CPU, jaringan, dan memori semuanya < 20%
selama 7 hari): Metabase + Postgres sudah memakai memori > 20% dari 12 GB, jadi aman selama stack menyala.

## 2. Domain DuckDNS

1. Masuk https://www.duckdns.org (login GitHub), buat subdomain, mis. `pantauharga`, isi IP publik VM.
2. `pantauharga.duckdns.org` untuk API dan `mb.pantauharga.duckdns.org` untuk Metabase otomatis menunjuk
   ke IP yang sama; tidak perlu didaftarkan terpisah.
3. Cek dari PC: `nslookup mb.pantauharga.duckdns.org` harus menjawab IP VM.

## 3. Siapkan VM

```bash
ssh -i <kunci-privat> ubuntu@<IP-VM>

sudo apt update && sudo apt -y upgrade
curl -fsSL https://get.docker.com | sudo sh
sudo usermod -aG docker ubuntu && exit        # keluar lalu ssh lagi supaya grup docker aktif
```

Repo private: buat **deploy key** baca-saja.

```bash
ssh-keygen -t ed25519 -f ~/.ssh/github_deploy -N ""
cat ~/.ssh/github_deploy.pub                   # tempel di GitHub > repo > Settings > Deploy keys (read-only)
printf 'Host github.com\n  IdentityFile ~/.ssh/github_deploy\n' >> ~/.ssh/config
git clone git@github.com:Devaaldo/siskaperbapo-price-intelligence.git
cd siskaperbapo-price-intelligence/deploy
cp .env.example .env && nano .env
```

Isi `.env` (kata sandi pakai `openssl rand -hex 24`, kunci embed `openssl rand -hex 32`):

| Variabel | Isi |
|---|---|
| `DOMAIN` | `pantauharga.duckdns.org` |
| `ACME_EMAIL` | email kamu (pemberitahuan sertifikat) |
| `FRONTEND_ORIGIN` | alamat Cloudflare Pages, diisi setelah langkah 7 (sementara boleh `http://localhost:5173`) |
| `POSTGRES_PASSWORD`, `METABASE_RO_PASSWORD` | acak, hex |
| `METABASE_SECRET_KEY` | 64 karakter hex |
| `LLM_API_KEY` | Google AI Studio key |
| `SISKAPERBAPO_APIKEY` | opsional, API key SPLP untuk menarik data harian lewat profil `airflow` |

## 4. Pindahkan database

Di **mesin yang menyimpan salinan Postgres** (Git Bash), dari folder repo. Perintah ini hanya
membaca DB lokal:

```bash
"/c/Program Files/PostgreSQL/18/bin/pg_dump.exe" -Fc -Z 6 -n siskaperbapo -n analytics \
  -U postgres -d <nama-db-lokal> -f siskaperbapo.dump
scp -i <kunci-privat> siskaperbapo.dump ubuntu@<IP-VM>:~/
```

Isi kedua skema sekitar 2 GB; file dump terkompresi jauh lebih kecil.

Di **VM**, nyalakan Postgres dulu lalu restore:

```bash
cd ~/siskaperbapo-price-intelligence/deploy
docker compose up -d db                        # pertama kali: initdb membuat database metabase + role metabase_ro
docker compose exec -T db pg_restore -U pantau -d siskaperbapo --no-owner --no-privileges < ~/siskaperbapo.dump
docker compose exec -T db psql -U pantau -d siskaperbapo < hak_baca_metabase.sql
docker compose exec db psql -U pantau -d siskaperbapo -c "select max(tanggal) from analytics.harga_clean_harian"
```

Alur ini (dump, restore lewat stdin, hak baca `metabase_ro`) sudah diuji pada Postgres 18 lokal.

## 5. Nyalakan semua layanan

```bash
docker compose up -d --build                   # db, metabase, geo, api, caddy
docker compose logs -f caddy                   # tunggu "certificate obtained successfully" untuk 2 nama
curl https://pantauharga.duckdns.org/api/health
```

`/api/health` harus menjawab `{"status":"ok","data_terakhir":"..."}`.

Untuk pembaruan otomatis harian lewat Airflow (`pipeline/ingest.py` + analitik + narasi), isi `SISKAPERBAPO_APIKEY`
di `deploy/.env` lalu nyalakan profil `airflow`:

```bash
docker compose --profile airflow up -d --build
```

UI Airflow hanya dibuka ke `127.0.0.1:8080`, jadi akses melalui SSH tunnel (`ssh -L 8080:127.0.0.1:8080 ubuntu@<IP-VM>`)
untuk mengaktifkan (unpause) DAG `siskaperbapo_price_intelligence`.

## 6. Metabase

1. Buka `https://mb.pantauharga.duckdns.org`, buat akun admin.
2. *Admin > Databases > Add database*: PostgreSQL, nama **Siskaperbapo**, host `db`, port `5432`,
   database `siskaperbapo`, user `metabase_ro`, kata sandi `METABASE_RO_PASSWORD`.
3. Peta Jawa Timur, embedding, dan kunci embed sudah diatur lewat environment di `docker-compose.yaml`.
4. *Admin > Settings > Authentication > API keys*: buat key di grup Administrators, simpan ke `~/mb_key.txt`.
5. Bangun dashboard dan kartu dari kode (ID kartu ditulis ke volume `api-data`, dibaca API):

```bash
docker compose exec -T api python scripts/build_dashboard.py \
  --url http://metabase:3000 --db-name Siskaperbapo --key-file /dev/stdin < ~/mb_key.txt
rm ~/mb_key.txt
```

## 7. Frontend di Cloudflare Pages

*Workers & Pages > Create > Pages > Connect to Git*, pilih repo ini:

| Pengaturan | Isi |
|---|---|
| Root directory | `web` |
| Build command | `npm run build` |
| Build output directory | `dist` |
| Environment variable | `VITE_API_URL` = `https://pantauharga.duckdns.org` |
| Environment variable | `NODE_VERSION` = `22` |

Setelah alamat `*.pages.dev` jadi, isi `FRONTEND_ORIGIN` di `deploy/.env` dengan alamat itu lalu
`docker compose up -d api` supaya CORS mengizinkannya.

## 8. Cek akhir

- [ ] `https://<pages>.pages.dev` terbuka, empat angka utama terisi
- [ ] kartu Metabase (tren, peta, termahal/termurah, pola tahunan) tampil dan ikut berganti saat komoditas dipilih
- [ ] Ringkasan AI: tahap berjalan lalu teks muncul dengan keterangan "Ditulis gemma-4-26b-a4b-it"
- [ ] `https://mb.<domain>` meminta login (dashboard tidak terbuka tanpa akun)

## Pembaruan dan perawatan

```bash
cd ~/siskaperbapo-price-intelligence && git pull && cd deploy && docker compose up -d --build
docker compose exec -T db pg_dump -U pantau -Fc siskaperbapo > ~/cadangan-$(date +%F).dump   # cadangan manual
```

## Kalau ada yang gagal

| Gejala | Penyebab paling mungkin |
|---|---|
| Caddy gagal mengambil sertifikat | DuckDNS belum menunjuk IP VM, atau port 80/443 belum dibuka di Security List |
| `curl` dari luar timeout padahal Security List benar | firewall Ubuntu bawaan Oracle: `sudo iptables -I INPUT 6 -p tcp -m multiport --dports 80,443 -j ACCEPT && sudo netfilter-persistent save` |
| Kartu Metabase kosong / error token | `METABASE_SECRET_KEY` beda dengan yang dipakai Metabase, atau `build_dashboard.py` belum dijalankan |
| Browser: error CORS | `FRONTEND_ORIGIN` tidak sama persis dengan alamat Pages (tanpa `/` di akhir) |
| Ringkasan AI selalu "Disusun dari templat" | `LLM_API_KEY` kosong/salah; cek `docker compose logs api` |
