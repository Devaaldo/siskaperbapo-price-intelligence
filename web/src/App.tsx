import { useEffect, useState } from "react";
import { KOMODITAS, ambil, fmtAngka, type Ikhtisar } from "./api";
import { Briefing } from "./briefing";
import { DashboardPublik } from "./metabase";
import { Sparkline } from "./mini";

/*
Satu halaman, urut dari jawaban ke detail:
1. judul = kalimat temuan untuk komoditas terpilih, terbaca dalam lima detik
2. papan harga lima komoditas, sekaligus pemilih komoditas
3. dashboard Metabase publik; filter komoditasnya dikunci dari pilihan di papan
4. ringkasan AI yang baru dibuat setelah diklik
*/

type Baris = Ikhtisar["komoditas"][number];

// arah perubahan ditulis dengan kata, bukan tanda +/-; satu desimal seperti di dashboard.
// Di bawah 0,05% dianggap stabil supaya tidak muncul "turun 0%".
const satuDesimal = new Intl.NumberFormat("id-ID", { minimumFractionDigits: 1, maximumFractionDigits: 1 });
function kataArah(p: number | null): string | null {
  if (p == null) return null;
  if (Math.abs(p) < 0.05) return "stabil";
  return `${p > 0 ? "naik" : "turun"} ${satuDesimal.format(Math.abs(p))}%`;
}

const judul = (label: string, kata: string | null) =>
  kata == null ? label : kata === "stabil" ? `${label} stabil dalam seminggu` : `${label} ${kata} dalam seminggu`;

const tanggalPanjang = (s: string) =>
  new Date(s).toLocaleDateString("id-ID", { day: "numeric", month: "long", year: "numeric" });

export default function App() {
  const [komoditas, setKomoditas] = useState<string>(KOMODITAS[0].nilai);
  const [ikhtisar, setIkhtisar] = useState<Ikhtisar | null>(null);
  const [galat, setGalat] = useState<string | null>(null);

  useEffect(() => {
    ambil<Ikhtisar>("/api/ikhtisar").then(setIkhtisar)
      .catch(() => setGalat("Server data tidak menjawab. Muat ulang halaman sebentar lagi."));
  }, []);

  const info = KOMODITAS.find((k) => k.nilai === komoditas)!;
  const kini = ikhtisar?.komoditas.find((k) => k.komoditas === komoditas);

  return (
    <div className="bingkai">
      <header className="atas">
        <span className="merek"><span className="logo" aria-hidden="true">J</span>Pantau Harga Jatim</span>
        <span className="redam kecil">Harga bahan pokok di 38 kabupaten/kota Jawa Timur</span>
      </header>

      <div className="judul" key={komoditas}>
        <h1 className="ganti">{kini ? judul(info.label, kataArah(kini.perubahan_7_hari_persen)) : info.label}</h1>
        {ikhtisar && kini && (
          <p className="redam ganti">
            Rata-rata Rp{fmtAngka(kini.harga)} per {info.satuan} dari 38 kabupaten/kota, data {tanggalPanjang(ikhtisar.tanggal)}.
          </p>
        )}
      </div>

      {galat && <p className="galat" role="alert">{galat}</p>}

      <div className="papan" role="radiogroup" aria-label="Pilih komoditas">
        {KOMODITAS.map((k) => (
          <Ubin key={k.nilai} label={k.label} satuan={k.satuan} aktif={k.nilai === komoditas}
                baris={ikhtisar?.komoditas.find((x) => x.komoditas === k.nilai)} pilih={() => setKomoditas(k.nilai)} />
        ))}
      </div>

      <section className="dashboard" aria-label={`Dashboard harga ${info.label.toLowerCase()}`}>
        <div key={komoditas} className="ganti"><DashboardPublik komoditas={komoditas} /></div>
      </section>

      <section className="panel panel-briefing">
        <Briefing komoditas={komoditas} label={info.label} />
      </section>

      <footer>
        Sumber: Siskaperbapo, Dinas Perindustrian dan Perdagangan Provinsi Jawa Timur. Batas wilayah: Badan Informasi
        Geospasial 2026. Perkiraan adalah hasil model statistik, bukan pernyataan resmi pemerintah.
      </footer>
    </div>
  );
}

function Ubin({ label, satuan, baris, aktif, pilih }:
              { label: string; satuan: string; baris?: Baris; aktif: boolean; pilih: () => void }) {
  const p = baris?.perubahan_7_hari_persen ?? null;
  const kata = kataArah(p);
  const tidakBiasa = baris ? baris.siaga + baris.waspada : 0;
  return (
    <button className="ubin" role="radio" aria-checked={aktif} onClick={pilih}>
      <span className="ubin-nama">{label}</span>
      <span className="ubin-harga">{baris ? `Rp${fmtAngka(baris.harga)}` : "…"}<small>/{satuan}</small></span>
      <span className={`ubin-arah ${kata?.split(" ")[0] ?? ""}`}>{kata && kata !== "stabil" ? `${kata} seminggu` : kata}</span>
      {baris && <Sparkline data={baris.spark} warna={aktif ? "var(--bingkai)" : "var(--hutan)"} tinggi={34} />}
      {/* hanya tampil kalau memang ada kab/kota berstatus waspada atau siaga */}
      {tidakBiasa > 0 && <span className="ubin-tanda">{tidakBiasa} wilayah harganya tidak biasa</span>}
    </button>
  );
}
