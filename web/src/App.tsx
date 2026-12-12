import { BookOpen, Database, ExternalLink, Info, LayoutDashboard, Menu, X } from "lucide-react";
import { type ReactNode, useEffect, useRef, useState } from "react";
import { flushSync } from "react-dom";
import { KOMODITAS, ambil, type Ikhtisar, type Ringkasan } from "./api";
import { Briefing } from "./briefing";
import { Logo } from "./logo";
import { KartuMetabase } from "./metabase";

/*
Aplikasi dashboard: sidebar kiri (Dashboard, Data, Metode, Tentang), konten kanan.
Dashboard = kartu-kartu Metabase yang di-embed satu per satu, lalu kartu Ringkasan AI di bawahnya.
Pergantian halaman dan komoditas memakai View Transitions: indikator aktif meluncur ke pilihan baru
dan isi halaman berganti dengan transisi; browser tanpa dukungan langsung berganti tanpa animasi.
*/

const HALAMAN = [
  { id: "dashboard", label: "Dashboard", Ikon: LayoutDashboard },
  { id: "data", label: "Data", Ikon: Database },
  { id: "metode", label: "Metode", Ikon: BookOpen },
  { id: "tentang", label: "Tentang", Ikon: Info },
] as const;
type IdHalaman = (typeof HALAMAN)[number]["id"];

const dariHash = (): IdHalaman =>
  (HALAMAN.find((h) => `#/${h.id}` === window.location.hash)?.id ?? "dashboard") as IdHalaman;
const tanggal = (s: string) => new Date(s).toLocaleDateString("id-ID", { day: "numeric", month: "long", year: "numeric" });

// jalankan perubahan state di dalam view transition kalau browser mendukung
function denganTransisi(ubah: () => void) {
  const doc = document as Document & { startViewTransition?: (cb: () => void) => unknown };
  if (!doc.startViewTransition || window.matchMedia("(prefers-reduced-motion: reduce)").matches) { ubah(); return; }
  doc.startViewTransition(() => flushSync(ubah));
}

export default function App() {
  const [halaman, setHalaman] = useState<IdHalaman>(dariHash);
  const [komoditas, setKomoditas] = useState<string>(KOMODITAS[0].nilai);
  const [ikhtisar, setIkhtisar] = useState<Ikhtisar | null>(null);
  const [laci, setLaci] = useState(false);

  useEffect(() => { ambil<Ikhtisar>("/api/ikhtisar").then(setIkhtisar).catch(() => {}); }, []);
  useEffect(() => {
    const ubah = () => denganTransisi(() => { setHalaman(dariHash()); window.scrollTo(0, 0); });
    window.addEventListener("hashchange", ubah);
    return () => window.removeEventListener("hashchange", ubah);
  }, []);
  useEffect(() => {
    if (!laci) return;
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") setLaci(false); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [laci]);

  const judul = HALAMAN.find((h) => h.id === halaman)!.label;
  const info = KOMODITAS.find((k) => k.nilai === komoditas)!;

  return (
    <div className="kerangka">
      <div className={`tirai ${laci ? "buka" : ""}`} onClick={() => setLaci(false)} aria-hidden="true" />
      <aside className={`sisi ${laci ? "buka" : ""}`} aria-label="Navigasi utama">
        <div className="sisi-kepala">
          <span className="merek"><Logo ukuran={36} /><span className="merek-teks"><b>Pantau Harga</b><small>Jawa Timur</small></span></span>
          <button className="tombol-ikon tutup-laci" onClick={() => setLaci(false)}><X size={18} strokeWidth={1.5} aria-hidden="true" /><span className="sr">Tutup menu</span></button>
        </div>
        <nav className="menu">
          {HALAMAN.map(({ id, label, Ikon }) => (
            <a key={id} href={`#/${id}`} aria-current={halaman === id ? "page" : undefined} onClick={() => setLaci(false)}>
              {halaman === id && <span className="menu-aktif" aria-hidden="true" />}
              <Ikon size={18} strokeWidth={1.5} aria-hidden="true" /><span>{label}</span>
            </a>
          ))}
        </nav>
        <div className="sisi-kaki">
          <p>Sumber data Siskaperbapo, Disperindag Jawa Timur</p>
          {ikhtisar && <p>Data terakhir {tanggal(ikhtisar.tanggal)}</p>}
        </div>
      </aside>

      <div className="isi">
        <header className="kepala">
          <div className="kepala-judul">
            <button className="tombol-ikon tombol-menu" aria-expanded={laci} onClick={() => setLaci(true)}>
              <Menu size={18} strokeWidth={1.5} aria-hidden="true" /><span className="sr">Buka menu</span>
            </button>
            <div>
              <p className="remah">Pantau Harga Jatim / {judul}</p>
              {halaman === "dashboard" ? (
                <h1 key={komoditas} className="judul-komoditas">
                  Harga <span className="judul-sorot">{info.label.toLowerCase()}</span> di Jawa Timur
                </h1>
              ) : <h1>{judul}</h1>}
              {halaman === "dashboard" && ikhtisar && (
                <p className="sub">Data {tanggal(ikhtisar.tanggal)}, rata-rata 38 kabupaten/kota, per {info.satuan}</p>
              )}
            </div>
          </div>
          {halaman === "dashboard" && (
            <div className="segmen" role="radiogroup" aria-label="Komoditas">
              {KOMODITAS.map((k) => (
                <button key={k.nilai} role="radio" aria-checked={k.nilai === komoditas}
                        onClick={() => denganTransisi(() => setKomoditas(k.nilai))}>
                  {k.nilai === komoditas && <span className="segmen-aktif" aria-hidden="true" />}
                  <span>{k.pendek}</span>
                </button>
              ))}
            </div>
          )}
        </header>

        <main className="halaman" key={halaman}>
          {halaman === "dashboard" && <Dashboard komoditas={komoditas} />}
          {halaman === "data" && <HalamanData ikhtisar={ikhtisar} />}
          {halaman === "metode" && <HalamanMetode />}
          {halaman === "tentang" && <HalamanTentang />}
        </main>

        <footer>
          Perkiraan adalah hasil model statistik, bukan pernyataan resmi pemerintah. Batas wilayah: Badan Informasi Geospasial 2026.
        </footer>
      </div>
    </div>
  );
}

/*
Embed Metabase OSS tidak bisa lebih pendek dari sekitar 600px (angka scalar ditaruh di tengah area itu),
jadi empat angka utama dibaca langsung dari API (database yang sama) dan grafiknya dari kartu Metabase.
*/
const TINGGI_METABASE = 600;
const satuDesimal = new Intl.NumberFormat("id-ID", { minimumFractionDigits: 1, maximumFractionDigits: 1 });

function Dashboard({ komoditas }: { komoditas: string }) {
  const info = KOMODITAS.find((k) => k.nilai === komoditas)!;
  const [ring, setRing] = useState<Ringkasan | null>(null);
  const [galat, setGalat] = useState(false);
  useEffect(() => {
    setRing(null);
    setGalat(false);
    ambil<Ringkasan>(`/api/ringkasan?komoditas=${encodeURIComponent(komoditas)}`)
      .then(setRing).catch(() => setGalat(true));
  }, [komoditas]);

  const h = ring?.harga;
  const r30 = ring?.ramalan.find((x) => x.horizon === 30);
  const ubah = h?.perubahan_7_hari_persen ?? null;
  const ke30 = h && r30 ? (r30.yhat / h.harga_rata - 1) * 100 : null;
  const tidakBiasa = ring ? (ring.status_anomali.waspada ?? 0) + (ring.status_anomali.siaga ?? 0) : null;
  const arah = (p: number | null) => p == null ? "" : Math.abs(p) < 0.05 ? "stabil" : `${p > 0 ? "naik" : "turun"} ${satuDesimal.format(Math.abs(p))}%`;
  const kelas = (p: number | null) => p == null || Math.abs(p) < 0.05 ? "" : p > 0 ? "naik" : "turun";

  if (galat) {
    return (
      <div className="grid">
        <Kartu kelas="sel-12">
          <p className="galat" role="alert">
            Angka harga tidak bisa dimuat karena server tidak menjawab. Muat ulang halaman sebentar lagi.
          </p>
        </Kartu>
      </div>
    );
  }

  return (
    <div className="grid">
      <Kartu kelas="sel-3 kpi">
        <p className="label">Harga rata-rata hari ini</p>
        <p className="kpi-angka">{h ? <>Rp<Hitung ke={Math.round(h.harga_rata)} /></> : "…"}<small>/{info.satuan}</small></p>
        <p className="label">{h ? `${h.kabkota_disurvei} kabupaten/kota tersurvei` : ""}</p>
      </Kartu>
      <Kartu kelas="sel-3 kpi">
        <p className="label">Dibanding seminggu lalu</p>
        <p className={`kpi-angka ${kelas(ubah)}`}>{h ? arah(ubah) || "belum ada" : "…"}</p>
        <p className="label">perubahan harga rata-rata provinsi</p>
      </Kartu>
      <Kartu kelas="sel-3 kpi">
        <p className="label">Perkiraan 30 hari</p>
        <p className="kpi-angka">{r30 ? <>Rp<Hitung ke={Math.round(r30.yhat)} /></> : "…"}<small>/{info.satuan}</small></p>
        <p className={`label ${kelas(ke30)}`}>{r30 ? `${arah(ke30)} dari hari ini` : ""}</p>
      </Kartu>
      <Kartu kelas="sel-3 kpi">
        <p className="label">Wilayah harga tidak biasa</p>
        <p className="kpi-angka">{tidakBiasa != null ? <Hitung ke={tidakBiasa} /> : "…"}<small> dari 38</small></p>
        <p className="label">status waspada atau siaga</p>
      </Kartu>
      <Kartu kelas="sel-12"><KartuMetabase kunci="publik_tren" komoditas={komoditas} tinggi={TINGGI_METABASE} eager /></Kartu>
      <Kartu kelas="sel-6"><KartuMetabase kunci="publik_peta" komoditas={komoditas} tinggi={TINGGI_METABASE} /></Kartu>
      <Kartu kelas="sel-6"><KartuMetabase kunci="publik_ujung" komoditas={komoditas} tinggi={TINGGI_METABASE} /></Kartu>
      <Kartu kelas="sel-12"><KartuMetabase kunci="publik_musiman" komoditas={komoditas} tinggi={TINGGI_METABASE} /></Kartu>
      <Kartu kelas="sel-12 kartu-ai"><Briefing komoditas={komoditas} label={info.label} /></Kartu>
    </div>
  );
}

// kartu muncul sekali saat pertama masuk layar
function Kartu({ kelas, children }: { kelas: string; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  const [terlihat, setTerlihat] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const io = new IntersectionObserver(([e]) => { if (e.isIntersecting) { setTerlihat(true); io.disconnect(); } }, { rootMargin: "0px 0px -40px 0px" });
    io.observe(el);
    return () => io.disconnect();
  }, []);
  return <section ref={ref} className={`kartu sel ${kelas} ${terlihat ? "terlihat" : ""}`}>{children}</section>;
}

// angka menghitung naik saat pertama terlihat
function Hitung({ ke }: { ke: number }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [n, setN] = useState(0);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) { setN(ke); return; }
    let id = 0;
    const io = new IntersectionObserver(([e]) => {
      if (!e.isIntersecting) return;
      io.disconnect();
      const mulai = performance.now();
      const langkah = (t: number) => {
        const k = Math.min(1, (t - mulai) / 900);
        setN(Math.round(ke * (1 - Math.pow(1 - k, 3))));
        if (k < 1) id = requestAnimationFrame(langkah);
      };
      id = requestAnimationFrame(langkah);
    });
    io.observe(el);
    return () => { io.disconnect(); cancelAnimationFrame(id); };
  }, [ke]);
  return <span ref={ref}>{n.toLocaleString("id-ID")}</span>;
}

function HalamanData({ ikhtisar }: { ikhtisar: Ikhtisar | null }) {
  return (
    <div className="grid">
      <Kartu kelas="sel-3 statistik"><p className="stat-angka"><Hitung ke={38} /></p><p className="label">kabupaten/kota disurvei</p></Kartu>
      <Kartu kelas="sel-3 statistik"><p className="stat-angka"><Hitung ke={67} /></p><p className="label">komoditas tercatat</p></Kartu>
      <Kartu kelas="sel-3 statistik"><p className="stat-angka"><Hitung ke={5} /></p><p className="label">komoditas di dashboard</p></Kartu>
      <Kartu kelas="sel-3 statistik"><p className="stat-angka">Okt 2023</p><p className="label">awal data harian</p></Kartu>

      <Kartu kelas="sel-7 teks">
        <h2>Dari mana datanya</h2>
        <p>Harga harian berasal dari Siskaperbapo (Sistem Informasi Ketersediaan dan Perkembangan Harga Bahan Pokok),
          dikelola Dinas Perindustrian dan Perdagangan Provinsi Jawa Timur. Petugas di 38 kabupaten/kota mencatat harga
          bahan pokok di pasar setiap hari.</p>
        <h2>Bagaimana data dibersihkan</h2>
        <ul>
          <li>Harga nol berarti komoditas tidak disurvei hari itu, jadi dianggap kosong, bukan gratis.</li>
          <li>Harga provinsi adalah rata-rata kabupaten/kota yang tersurvei pada tanggal itu.</li>
          <li>Kode wilayah yang kosong diisi dari catatan lain wilayah yang sama, supaya peta tidak bolong.</li>
        </ul>
      </Kartu>
      <Kartu kelas="sel-5 teks">
        <h2>Komoditas di dashboard</h2>
        <ul className="daftar-garis">
          {KOMODITAS.map((k) => <li key={k.nilai}><span>{k.label}</span><span className="label">per {k.satuan}</span></li>)}
        </ul>
        {ikhtisar && <p className="label">Data terakhir {tanggal(ikhtisar.tanggal)}</p>}
        <h2>Batas wilayah peta</h2>
        <p>Badan Informasi Geospasial, 2026.</p>
      </Kartu>
    </div>
  );
}

function HalamanMetode() {
  return (
    <div className="grid">
      <Kartu kelas="sel-6 teks">
        <h2>Cara perkiraan dibuat</h2>
        <p>Enam cara meramal diuji di 12 periode 30 hari selama setahun terakhir: harga terakhir, harga pekan lalu,
          rata-rata 7 hari, LightGBM, LightGBM selisih, dan gabungan harga terakhir dengan LightGBM.</p>
        <p>Yang paling tepat dipilih per komoditas dan per jarak hari. Untuk sampai sekitar dua minggu, harga terakhir
          paling sulit dikalahkan; di jarak lebih jauh, gabungan lebih tepat pada cabe, bawang, dan telur.</p>
      </Kartu>
      <Kartu kelas="sel-6 teks">
        <h2>Kisaran perkiraan</h2>
        <p>Kisaran 80% dibentuk dari kesalahan perkiraan di 6 periode uji lama, lalu diperiksa di 6 periode uji baru:
          rata-rata harga sebenarnya masuk kisaran 86 dari 100 kali.</p>
        <h2>Harga tidak biasa</h2>
        <p>Diadaptasi dari indikator anomali harga pangan FAO (SDG 2.c.1): laju kenaikan 3 dan 12 bulan dibandingkan dengan
          riwayat wilayah itu sendiri. Nilai 0,5 ke atas berstatus waspada, 1 ke atas siaga.</p>
      </Kartu>
      <Kartu kelas="sel-12 teks">
        <h2>Ringkasan AI</h2>
        <p>Ringkasan ditulis model bahasa Gemma 4 hanya dari angka di database. Setiap angka di teksnya dicocokkan ulang;
          kalau ada yang tidak cocok, model diminta menulis ulang, dan kalau masih salah, ringkasan disusun dari templat.</p>
        <h2>Batasan</h2>
        <p>Model hanya memakai riwayat harga dan kalender hari besar, belum cuaca, panen, atau pasokan. Data baru sekitar
          tiga tahun, jadi baru ada tiga kali Lebaran untuk dipelajari.</p>
      </Kartu>
    </div>
  );
}

const TUMPUKAN = ["PostgreSQL", "Python, pandas, LightGBM", "Apache Airflow", "Metabase", "FastAPI", "React dan Vite", "Gemma 4"];

function HalamanTentang() {
  return (
    <div className="grid">
      <Kartu kelas="sel-7 teks">
        <h2>Tentang Pantau Harga Jatim</h2>
        <p>Dashboard ini memantau harga lima bahan pokok di 38 kabupaten/kota Jawa Timur, memperkirakan harga 30 hari ke
          depan, dan menandai wilayah yang harganya naik tidak biasa.</p>
        <h2>Pembuat</h2>
        <p>Muhammad Akbar Pradana, mahasiswa Informatika Universitas Jenderal Achmad Yani Yogyakarta (UNJAYA),
          sebagai proyek akhir magang Data Engineering &amp; Data Science di SEAL (Social Economic Accelerator Lab).</p>
        <ul className="daftar-garis">
          <li>
            <span>Portofolio</span>
            <a className="tautan-luar" href="https://akbarprdna.my.id" target="_blank" rel="noopener noreferrer">
              akbarprdna.my.id <ExternalLink size={14} strokeWidth={1.75} aria-hidden="true" />
            </a>
          </li>
          <li>
            <span>GitHub</span>
            <a className="tautan-luar" href="https://github.com/Devaaldo" target="_blank" rel="noopener noreferrer">
              github.com/Devaaldo <ExternalLink size={14} strokeWidth={1.75} aria-hidden="true" />
            </a>
          </li>
        </ul>
      </Kartu>
      <Kartu kelas="sel-5 teks">
        <h2>Dibangun dengan</h2>
        <ul className="daftar-garis">{TUMPUKAN.map((t) => <li key={t}>{t}</li>)}</ul>
      </Kartu>
    </div>
  );
}
