import { useEffect, useRef, useState } from "react";
import { API, ambil, type EmbedConfig } from "./api";

/*
Kartu Metabase satu per satu lewat guest embed. embed.js mendefinisikan <metabase-question>, yang
meminta token ke backend (POST /api/metabase-guest-token) sambil membawa custom-context = komoditas
terpilih. Backend mengunci filter komoditas di token dan hanya menandatangani kartu yang dipublikasikan
build_dashboard.py, jadi pilihan di web jadi satu-satunya kontrol. Secret key tidak pernah ke browser.
*/

declare global {
  interface Window { metabaseConfig?: Record<string, unknown> }
}
declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "metabase-question": { "question-id": number; "with-title"?: string; "with-downloads"?: string;
                             "custom-context"?: string; class?: string; key?: string; style?: React.CSSProperties };
    }
  }
}

let muat: Promise<EmbedConfig> | null = null;
function siapkan(): Promise<EmbedConfig> {
  return (muat ??= ambil<EmbedConfig>("/api/embed-config").then((config) => new Promise((ok, gagal) => {
    window.metabaseConfig = {
      instanceUrl: config.instance_url,
      isGuest: true,
      guestEmbedProviderUri: `${API || window.location.origin}/api/metabase-guest-token`,
      // warna dan font tema kustom hanya berlaku di Metabase Pro/Enterprise; OSS cukup memilih preset
      theme: { preset: "light" },
    };
    const s = document.createElement("script");
    s.src = `${config.instance_url}/app/embed.js`;
    s.onload = () => ok(config);
    s.onerror = () => gagal(new Error("embed.js"));
    document.head.appendChild(s);
  })));
}

// kunci kartu = kunci di scripts/build_dashboard.py (KARTU_PUBLIK); lazy-mount agar 4 iframe tidak rebutan saat buka halaman
export function KartuMetabase({ kunci, komoditas, tinggi, eager = false }: {
  kunci: string; komoditas: string; tinggi: number; eager?: boolean;
}) {
  const wadahRef = useRef<HTMLDivElement>(null);
  const [aktif, setAktif] = useState(Boolean(eager));
  const [config, setConfig] = useState<EmbedConfig | null>(null);
  const [galat, setGalat] = useState(false);

  useEffect(() => {
    if (aktif) return;
    const el = wadahRef.current;
    if (!el) return;
    const io = new IntersectionObserver(
      ([e]) => { if (e.isIntersecting) { setAktif(true); io.disconnect(); } },
      { rootMargin: "240px 0px" },
    );
    io.observe(el);
    return () => io.disconnect();
  }, [aktif]);

  useEffect(() => {
    if (!aktif) return;
    siapkan().then(setConfig).catch(() => setGalat(true));
  }, [aktif]);

  const id = config?.kartu[kunci];
  return (
    <div ref={wadahRef}>
      {galat ? (
        <p className="galat">Grafik tidak bisa dimuat karena server Metabase tidak menjawab. Muat ulang halaman sebentar lagi.</p>
      ) : !aktif || !config ? (
        <div className="memuat-kotak" style={{ height: tinggi }} aria-busy="true">Memuat…</div>
      ) : id == null ? (
        <p className="galat">Kartu {kunci} belum dipublikasikan. Jalankan scripts/build_dashboard.py.</p>
      ) : (
        <metabase-question key={`${kunci}-${komoditas}`} question-id={id} with-title="true" with-downloads="false"
                           custom-context={komoditas} class="embed-kartu" style={{ height: tinggi }} />
      )}
    </div>
  );
}
