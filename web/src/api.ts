// Klien backend FastAPI. VITE_API_URL kosong = origin yang sama (dev pakai proxy Vite).
export const API = (import.meta.env.VITE_API_URL ?? "").replace(/\/$/, "");

export type Ramalan = { horizon: number; model: string; yhat: number; bawah_80: number; atas_80: number };
export type Ringkasan = {
  komoditas: string;
  harga: { tanggal: string; harga_rata: number; perubahan_7_hari_persen: number | null;
           koefisien_variasi_persen: number; kabkota_disurvei: number } | null;
  status_anomali: Record<string, number>;
  ramalan: Ramalan[];
};
export type Ikhtisar = {
  tanggal: string;
  komoditas: { komoditas: string; harga: number; perubahan_7_hari_persen: number | null; spark: number[];
               siaga: number; waspada: number }[];
};
export type Posisi = { terendah: number; tertinggi: number; rata: number; persentil: number };
export type Wilayah = { kode: string; kabkota: string; harga: number; selisih_persen: number;
                        status: "normal" | "waspada" | "siaga" | null; ipa: number | null; volatilitas: number | null };
export type Tren = {
  aktual: { tanggal: string; harga: number }[];
  ramalan: { tanggal: string; horizon: number; model: string; yhat: number; bawah: number; atas: number }[];
};
export type Musiman = { tahun: number; minggu: number; harga: number }[];
export type Evaluasi = {
  model: { horizon: number; model: string; jendela: number; mae: number; mase: number }[];
  pilihan: { komoditas: string; model: string; horizon: number }[];
  cakupan_interval: { komoditas: string; nominal: number; cakupan: number; lebar_rata_pers: number; n_obs: number }[];
};
export type EmbedConfig = { instance_url: string; dashboard: number; kartu: Record<string, number> };

export async function ambil<T>(path: string): Promise<T> {
  const r = await fetch(`${API}${path}`);
  if (!r.ok) throw new Error(`${path}: ${r.status}`);
  return r.json() as Promise<T>;
}

// POST yang membalas text/event-stream; tiap event diteruskan ke onEvent saat tiba.
export async function aliran(path: string, body: unknown, onEvent: (jenis: string, data: any) => void) {
  const r = await fetch(`${API}${path}`, {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  if (!r.ok || !r.body) throw new Error(`${path}: ${r.status}`);
  const baca = r.body.pipeThrough(new TextDecoderStream()).getReader();
  let sisa = "";
  for (;;) {
    const { value, done } = await baca.read();
    if (done) break;
    sisa += value;
    const blok = sisa.split("\n\n");
    sisa = blok.pop() ?? "";
    for (const b of blok) {
      const jenis = b.match(/^event: (.*)$/m)?.[1];
      const data = b.match(/^data: (.*)$/m)?.[1];
      if (jenis && data) onEvent(jenis, JSON.parse(data));
    }
  }
}

const rupiah = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 0 });
const persen = new Intl.NumberFormat("id-ID", { maximumFractionDigits: 1, signDisplay: "exceptZero" });
export const fmtRp = (n: number) => `Rp${rupiah.format(n)}`;
export const fmtAngka = (n: number) => rupiah.format(n);
export const fmtPersen = (n: number) => `${persen.format(n)}%`;
export const fmtTanggal = (s: string) =>
  new Date(s).toLocaleDateString("id-ID", { day: "numeric", month: "short", year: "numeric" });

export const KOMODITAS = [
  { nilai: "Cabe Rawit Merah / kg", label: "Cabe rawit merah", pendek: "Cabe rawit", satuan: "kg" },
  { nilai: "Bawang Merah / kg", label: "Bawang merah", pendek: "Bawang merah", satuan: "kg" },
  { nilai: "Beras Premium / kg", label: "Beras premium", pendek: "Beras", satuan: "kg" },
  { nilai: "Telur Ayam Ras / kg", label: "Telur ayam ras", pendek: "Telur", satuan: "kg" },
  { nilai: "Minyak Goreng Kemasan Premium / liter", label: "Minyak goreng kemasan", pendek: "Minyak goreng", satuan: "liter" },
] as const;
export type Info = (typeof KOMODITAS)[number];

// singkat nama kab/kota untuk label peta: "Kabupaten Ngawi" -> "Ngawi", "Kota Malang" tetap
export const singkat = (n: string) => n.replace(/^Kabupaten /, "");
