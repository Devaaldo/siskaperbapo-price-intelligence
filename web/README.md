# Web: Pantau Harga Jatim

Frontend publik dashboard harga pangan Jawa Timur. React 19 + Vite 8 + TypeScript, tanpa state
library dan tanpa CSS framework: satu stylesheet, satu klien API.

```bash
npm ci
npm run dev      # http://localhost:5173, /api diteruskan ke FastAPI di :8000 (lihat vite.config.ts)
npm run lint     # oxlint
npm run build    # tsc -b && vite build -> dist/
```

`VITE_API_URL` = alamat backend saat produksi (Cloudflare Pages). Kosong berarti origin yang
sama, dipakai saat dev karena Vite meneruskan `/api` ke uvicorn lokal.

## Isi

| Berkas | Fungsi |
|---|---|
| `src/App.tsx` | kerangka: sidebar, hash routing (Dashboard, Data, Metode, Tentang), grid 12 kolom, empat KPI dari `/api/ringkasan` |
| `src/metabase.tsx` | kartu Metabase guest embed lewat `<metabase-question>`, dipasang saat masuk layar (IntersectionObserver), token dari backend |
| `src/briefing.tsx` | Ringkasan AI on-demand: tombol, tahap SSE nyata (baca data, model menulis, cek angka), teks muncul setelah lolos pemeriksa angka |
| `src/api.ts` | tipe respons backend, `fetch` JSON, pembaca text/event-stream, format angka Indonesia |
| `src/styles.css` | seluruh tampilan; gerak memakai view transition + reveal saat scroll, semuanya mati saat `prefers-reduced-motion` |
| `src/logo.tsx` | tanda tenda pasar dengan garis tren, dipakai juga sebagai favicon |

Dashboard menampilkan kartu Metabase apa adanya (OSS): empat angka utama sengaja dibaca dari API
sendiri karena embed Metabase tidak bisa lebih pendek dari sekitar 600px. Warna dan font tema
embed hanya tersedia di Metabase Pro, jadi kartu memakai preset terang.
