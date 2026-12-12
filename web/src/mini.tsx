// Garis tren kecil 30 hari untuk papan harga, digambar langsung sebagai SVG.
export function Sparkline({ data, warna = "var(--hutan)", tinggi = 40 }: { data: number[]; warna?: string; tinggi?: number }) {
  if (data.length < 2) return null;
  const min = Math.min(...data), maks = Math.max(...data), lebar = 160;
  const y = (v: number) => tinggi - 3 - ((v - min) / (maks - min || 1)) * (tinggi - 6);
  const titik = data.map((v, i) => `${(i / (data.length - 1)) * lebar},${y(v)}`).join(" ");
  return (
    <svg className="spark" viewBox={`0 0 ${lebar} ${tinggi}`} preserveAspectRatio="none" aria-hidden="true">
      <polyline points={`0,${tinggi} ${titik} ${lebar},${tinggi}`} fill={warna} opacity="0.1" stroke="none" />
      <polyline points={titik} fill="none" stroke={warna} strokeWidth="2" vectorEffect="non-scaling-stroke"
                strokeLinejoin="round" strokeLinecap="round" />
      <circle cx={lebar} cy={y(data[data.length - 1])} r="3" fill={warna} />
    </svg>
  );
}
