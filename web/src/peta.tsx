import { geoIdentity, geoPath } from "d3-geo";
import type { Feature, FeatureCollection, Geometry } from "geojson";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { fmtPersen, fmtRp, singkat, type Wilayah } from "./api";

/*
Peta Jawa Timur miring (isometrik) dari GeoJSON BIG 2026. Lempengan tebal dibuat dari beberapa
salinan siluet yang didorong ke belakang dengan translateZ; warna kab/kota = selisih harga
terhadap rata-rata provinsi. Label melayang diposisikan dengan mengukur titik tengah kab/kota
setelah transformasi 3D, jadi tetap menempel walau ukuran layar berubah.
*/

type Fitur = Feature<Geometry, { kode: string; nama: string }>;
let geoCache: Promise<FeatureCollection<Geometry, { kode: string; nama: string }>> | null = null;
const muatGeo = () => (geoCache ??= fetch("/jatim_kabkota.json").then((r) => r.json()));

const W = 640, H = 430, LAPIS = 9;
const MURAH = [79, 127, 94], NETRAL = [236, 234, 226], MAHAL = [194, 96, 58];
const campur = (a: number[], b: number[], t: number) => `rgb(${a.map((v, i) => Math.round(v + (b[i] - v) * t)).join(",")})`;
export const warnaSelisih = (s: number) => {
  const t = Math.max(-1, Math.min(1, s / 15));
  return t < 0 ? campur(NETRAL, MURAH, -t) : campur(NETRAL, MAHAL, t);
};

type Tag = { kode: string; judul: string; isi: string; nada: "mahal" | "murah" | "siaga" | "waspada" };

export function PetaIso({ wilayah, satuan }: { wilayah: Wilayah[]; satuan: string }) {
  const [geo, setGeo] = useState<FeatureCollection<Geometry, { kode: string; nama: string }> | null>(null);
  const [posisi, setPosisi] = useState<Record<string, { x: number; y: number; bawah: boolean }>>({});
  const [hover, setHover] = useState<{ w: Wilayah; x: number; y: number } | null>(null);
  const panggung = useRef<HTMLDivElement>(null);

  useEffect(() => { muatGeo().then(setGeo); }, []);

  const peta = useMemo(() => {
    if (!geo) return null;
    // proyeksi planar: GeoJSON RFC 7946 berputar berlawanan arah jarum jam, yang oleh proyeksi
    // bola d3 dibaca sebagai "seluruh dunia kecuali wilayah ini". Dekat khatulistiwa, hasilnya
    // praktis sama dengan Mercator.
    // skala dari kotak daratan utama + Madura; pulau jauh (Bawean, Kangean, Masalembu) boleh
    // keluar bingkai supaya daratan utama tidak mengecil
    const kotak = { type: "MultiPoint" as const, coordinates: [[111.0, -8.8], [114.65, -6.85]] };
    const proj = geoIdentity().reflectY(true).fitSize([W, H], kotak);
    const path = geoPath(proj);
    return geo.features.map((f: Fitur) => ({ kode: f.properties.kode, d: path(f) ?? "", c: path.centroid(f) }));
  }, [geo]);

  const perKode = useMemo(() => Object.fromEntries(wilayah.map((w) => [w.kode, w])), [wilayah]);

  const tags: Tag[] = useMemo(() => {
    if (!wilayah.length) return [];
    const urut = [...wilayah].sort((a, b) => b.harga - a.harga);
    const mahal = urut[0], murah = urut[urut.length - 1];
    const alarm = wilayah.filter((w) => w.status === "siaga" || w.status === "waspada")
      .sort((a, b) => (b.ipa ?? 0) - (a.ipa ?? 0))[0];
    const t: Tag[] = [
      { kode: mahal.kode, judul: `Termahal: ${singkat(mahal.kabkota)}`, isi: `${fmtRp(mahal.harga)}/${satuan}, ${fmtPersen(mahal.selisih_persen)} dari rata-rata`, nada: "mahal" },
      { kode: murah.kode, judul: `Termurah: ${singkat(murah.kabkota)}`, isi: `${fmtRp(murah.harga)}/${satuan}, ${fmtPersen(murah.selisih_persen)} dari rata-rata`, nada: "murah" },
    ];
    if (alarm && alarm.kode !== mahal.kode && alarm.kode !== murah.kode)
      t.push({ kode: alarm.kode, judul: `${alarm.status === "siaga" ? "Siaga" : "Waspada"}: ${singkat(alarm.kabkota)}`,
               isi: `Indikator anomali ${String(alarm.ipa).replace(".", ",")}`, nada: alarm.status as "siaga" | "waspada" });
    return t;
  }, [wilayah, satuan]);

  // ukur posisi layar titik tengah setelah transformasi 3D
  useLayoutEffect(() => {
    const el = panggung.current;
    if (!el || !peta) return;
    const ukur = () => {
      const dasar = el.getBoundingClientRect();
      const hasil: Record<string, { x: number; y: number; bawah: boolean }> = {};
      const titik = [...el.querySelectorAll<SVGCircleElement>("circle[data-kode]")].map((c) => {
        const r = c.getBoundingClientRect();
        return { kode: c.dataset.kode!, x: r.left + r.width / 2 - dasar.left, y: r.top + r.height / 2 - dasar.top };
      }).sort((a, b) => a.y - b.y);
      // label tidak boleh tertutup panel samping (di halaman ikhtisar): geser ke area yang terlihat
      const hero = el.closest(".hero-panel");
      const kiri = hero?.querySelector(".kiri")?.getBoundingClientRect();
      const kanan = hero?.querySelector(".kanan")?.getBoundingClientRect();
      const minX = (kiri ? kiri.right - dasar.left : 0) + 125;
      const maxX = (kanan ? kanan.left - dasar.left : dasar.width) - 125;
      // label yang terlalu dekat dengan label sebelumnya dipindah ke bawah titiknya
      titik.forEach((t, i) => {
        const tabrak = titik.slice(0, i).some((u) => !hasil[u.kode].bawah && Math.abs(u.x - t.x) < 230 && Math.abs(u.y - t.y) < 70);
        hasil[t.kode] = { x: Math.min(Math.max(t.x, minX), maxX), y: t.y, bawah: tabrak };
      });
      setPosisi(hasil);
    };
    ukur();
    const ro = new ResizeObserver(ukur);
    ro.observe(el);
    return () => ro.disconnect();
  }, [peta, tags]);

  if (!peta) return <div className="peta-panggung memuat" aria-busy="true">Memuat peta…</div>;

  return (
    <div className="peta-panggung" ref={panggung} onMouseLeave={() => setHover(null)}>
      <div className="peta-iso">
        {Array.from({ length: LAPIS }, (_, i) => (
          <svg key={i} className="lapis" viewBox={`0 0 ${W} ${H}`} style={{ transform: `translateZ(${-(i + 1) * 2.2}px)` }} aria-hidden="true">
            {peta.map((p) => <path key={p.kode} d={p.d} />)}
          </svg>
        ))}
        <svg className="atas" viewBox={`0 0 ${W} ${H}`} role="img"
             aria-label="Peta harga 38 kabupaten/kota Jawa Timur, warna menunjukkan selisih dari rata-rata provinsi">
          {peta.map((p) => {
            const w = perKode[p.kode];
            return (
              <path key={p.kode} d={p.d} fill={w ? warnaSelisih(w.selisih_persen) : "#e3e3dc"}
                    className={w?.status === "siaga" ? "siaga" : w?.status === "waspada" ? "waspada" : undefined}
                    onMouseMove={(e) => {
                      if (!w) return;
                      const b = panggung.current!.getBoundingClientRect();
                      setHover({ w, x: e.clientX - b.left, y: e.clientY - b.top });
                    }} />
            );
          })}
          {peta.filter((p) => tags.some((t) => t.kode === p.kode)).map((p) => (
            <circle key={p.kode} data-kode={p.kode} cx={p.c[0]} cy={p.c[1]} r="4" className="penanda" />
          ))}
        </svg>
      </div>

      {tags.map((t) => posisi[t.kode] && (
        <div key={t.kode} className={`tag tag-${t.nada}${posisi[t.kode].bawah ? " tag-bawah" : ""}`}
             style={{ left: posisi[t.kode].x, top: posisi[t.kode].y }}>
          <span className="tag-judul">{t.judul}</span>
          <span className="tag-isi">{t.isi}</span>
        </div>
      ))}

      {hover && (
        <div className="tooltip" style={{ left: hover.x, top: hover.y }} role="status">
          <strong>{hover.w.kabkota}</strong>
          <span>{fmtRp(hover.w.harga)}/{satuan}, {fmtPersen(hover.w.selisih_persen)} dari rata-rata provinsi</span>
          {hover.w.status && hover.w.status !== "normal" && <span className={`pil pil-${hover.w.status}`}>{hover.w.status}</span>}
        </div>
      )}

      <div className="legenda-peta" aria-hidden="true">
        <span>Lebih murah</span><i /><span>Lebih mahal dari rata-rata provinsi</span>
      </div>
    </div>
  );
}
