import { useEffect, useRef, useState } from "react";
import { aliran } from "./api";

/*
Ringkasan AI yang baru dibuat saat diminta. Tiap baris tahap mengikuti event SSE dari backend
(data dibaca, model menulis, angka dicek), jadi yang terlihat "berpikir" memang proses yang
sedang berjalan. Teks baru ditampilkan setelah semua angkanya lolos pemeriksaan.
*/

type Tahap = { id: string; teks: string; status: "tunggu" | "jalan" | "selesai" | "ulang" };
type Hasil = { narasi: string; status: "llm" | "template"; model: string; percobaan: number;
               tersimpan: boolean; dibuat: number; alasan?: string };

const AWAL: Tahap[] = [
  { id: "data", teks: "Membaca harga 38 kabupaten/kota", status: "tunggu" },
  { id: "menulis", teks: "Model bahasa menulis ringkasan", status: "tunggu" },
  { id: "cek", teks: "Mencocokkan setiap angka dengan data", status: "tunggu" },
];

export function Briefing({ komoditas, label }: { komoditas: string; label: string }) {
  const [tahap, setTahap] = useState<Tahap[] | null>(null);
  const [hasil, setHasil] = useState<Hasil | null>(null);
  const [tampil, setTampil] = useState("");
  const [galat, setGalat] = useState<string | null>(null);
  const [detik, setDetik] = useState(0);
  const jalan = tahap !== null && !hasil && !galat;
  const mulaiRef = useRef(0);

  // ganti komoditas = briefing lama tidak berlaku lagi
  useEffect(() => { setTahap(null); setHasil(null); setTampil(""); setGalat(null); }, [komoditas]);

  useEffect(() => {
    if (!jalan) return;
    const t = setInterval(() => setDetik(Math.round((Date.now() - mulaiRef.current) / 1000)), 250);
    return () => clearInterval(t);
  }, [jalan]);

  // tampilkan teks bertahap setelah lolos pemeriksaan
  useEffect(() => {
    if (!hasil) return;
    const reduksi = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    if (reduksi) { setTampil(hasil.narasi); return; }
    let i = 0;
    const t = setInterval(() => {
      i = Math.min(hasil.narasi.length, i + 4);
      setTampil(hasil.narasi.slice(0, i));
      if (i >= hasil.narasi.length) clearInterval(t);
    }, 16);
    return () => clearInterval(t);
  }, [hasil]);

  const ubah = (id: string, status: Tahap["status"], teks?: string) =>
    setTahap((t) => t && t.map((x) => (x.id === id ? { ...x, status, teks: teks ?? x.teks } : x)));

  async function buat() {
    setTahap(AWAL.map((t, i) => ({ ...t, status: i === 0 ? "jalan" : "tunggu" })));
    setHasil(null); setTampil(""); setGalat(null); setDetik(0);
    mulaiRef.current = Date.now();
    try {
      await aliran("/api/briefing", { komoditas }, (jenis, d) => {
        if (jenis === "data") {
          ubah("data", "selesai", `Membaca harga ${d.kabkota} kabupaten/kota per ${new Date(d.tanggal).toLocaleDateString("id-ID", { day: "numeric", month: "long" })}`);
          if (!d.tersimpan) ubah("menulis", "jalan");
        } else if (jenis === "menulis") {
          ubah("cek", "tunggu");
          ubah("menulis", "jalan", d.percobaan > 1 ? "Model bahasa menulis ulang dengan koreksi" : "Model bahasa menulis ringkasan");
        } else if (jenis === "cek") {
          ubah("menulis", "selesai");
          ubah("cek", d.masalah.length ? "ulang" : "selesai",
               d.masalah.length ? `${d.salah.length || "Ada"} angka tidak cocok dengan data, minta tulis ulang`
                                : `${d.angka} angka dicocokkan, semuanya sesuai data`);
        } else if (jenis === "hasil") {
          if (d.status === "template") {
            // model gagal: tahap model ditandai gagal, bukan dicentang
            const awal = d.alasan ? d.alasan[0].toUpperCase() + d.alasan.slice(1) : "Model bahasa tidak tersedia";
            setTahap((t) => t && t.map((x) => (x.id === "menulis" && x.status !== "selesai" ? { ...x, status: "ulang", teks: awal }
              : x.id === "cek" && x.status !== "selesai" ? { ...x, status: "selesai", teks: "Ringkasan disusun dari templat, langsung dari data" }
              : x)));
          } else {
            setTahap((t) => t && t.map((x) => (x.status === "jalan" || x.status === "tunggu"
              ? { ...x, status: "selesai", teks: d.tersimpan ? `${x.teks} (tersimpan)` : x.teks } : x)));
          }
          setHasil(d);
        } else if (jenis === "galat") {
          setGalat(d.pesan);
        }
      });
    } catch {
      setGalat("Ringkasan tidak bisa dibuat karena server tidak menjawab. Coba lagi sebentar lagi.");
    }
  }

  return (
    <div className="briefing">
      <div className="panel-kepala">
        <h2>Ringkasan AI: {label.toLowerCase()}</h2>
        {tahap && !jalan && <button className="tombol-teks" onClick={buat}>Buat ulang</button>}
      </div>

      {!tahap && (
        <>
          <p className="redam">Ringkasan harga hari ini, ditulis model bahasa lalu diperiksa angka per angka terhadap data.</p>
          <button className="tombol-utama" onClick={buat}>Buat ringkasan</button>
        </>
      )}

      {tahap && (
        <ol className="tahap" aria-live="polite">
          {tahap.map((t) => (
            <li key={t.id} className={`tahap-${t.status}`}>
              <span className="tanda" aria-hidden="true" />
              {t.teks}
            </li>
          ))}
        </ol>
      )}
      {jalan && <p className="redam kecil">Berjalan {detik} detik</p>}
      {galat && <p className="galat" role="alert">{galat}</p>}

      {hasil && (
        <div className="hasil-briefing">
          <p>{tampil}<span className={tampil.length < hasil.narasi.length ? "kursor" : "kursor selesai"} aria-hidden="true" /></p>
          <p className="redam kecil">
            {hasil.status === "llm"
              ? `Ditulis ${hasil.model}${hasil.percobaan > 1 ? " pada percobaan kedua" : ""}, ${new Date(hasil.dibuat * 1000).toLocaleTimeString("id-ID", { hour: "2-digit", minute: "2-digit" })}.`
              : "Disusun dari templat karena model bahasa tidak menghasilkan teks yang lolos pemeriksaan. Coba buat ulang nanti."}
          </p>
        </div>
      )}
    </div>
  );
}
