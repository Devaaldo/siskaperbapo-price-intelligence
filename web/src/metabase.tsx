import { useEffect, useState } from "react";
import { API, ambil, type EmbedConfig } from "./api";

/*
Dashboard publik Metabase lewat guest embed. embed.js mendefinisikan <metabase-dashboard>, yang
meminta token ke backend (POST /api/metabase-guest-token) sambil membawa custom-context = komoditas
terpilih. Backend mengunci filter komoditas di token, jadi filter Metabase tidak tampil dan pilihan
di web jadi satu-satunya kontrol. Secret key tidak pernah sampai ke browser.
*/

declare global {
  interface Window { metabaseConfig?: Record<string, unknown> }
}
declare module "react" {
  namespace JSX {
    interface IntrinsicElements {
      "metabase-dashboard": { "dashboard-id": number; "with-title"?: string; "with-downloads"?: string;
                              "custom-context"?: string; class?: string; key?: string };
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
      theme: {
        fontFamily: "Plus Jakarta Sans",
        colors: { brand: "#2f5d46", "text-primary": "#1e2a22", "text-secondary": "#6b776e",
                  background: "#fbfbf8", border: "#dfe4dc" },
      },
    };
    const s = document.createElement("script");
    s.src = `${config.instance_url}/app/embed.js`;
    s.onload = () => ok(config);
    s.onerror = () => gagal(new Error("embed.js"));
    document.head.appendChild(s);
  })));
}

export function DashboardPublik({ komoditas }: { komoditas: string }) {
  const [config, setConfig] = useState<EmbedConfig | null>(null);
  const [galat, setGalat] = useState(false);
  useEffect(() => { siapkan().then(setConfig).catch(() => setGalat(true)); }, []);

  if (galat) return <p className="galat">Dashboard tidak bisa dimuat karena server Metabase tidak menjawab. Muat ulang halaman sebentar lagi.</p>;
  if (!config) return <div className="memuat-kotak" aria-busy="true">Memuat dashboard harga…</div>;
  return (
    <metabase-dashboard
      key={komoditas}
      dashboard-id={config.dashboard}
      with-title="false"
      custom-context={komoditas}
      class="embed-publik"
    />
  );
}
