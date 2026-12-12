import { LineChart } from "echarts/charts";
import { GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { useEffect, useMemo, useRef } from "react";
import { fmtRp, type Tren } from "./api";

echarts.use([LineChart, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer]);

/*
Grafik utama prakiraan (pola cone chart): masa lalu garis netral solid, perkiraan garis biru putus-putus
dengan kerucut kisaran 80% yang melebar, dan garis "hari ini" yang memisahkan keduanya.
Satu aksen per grafik: biru hanya untuk perkiraan. Warna lolos validate_palette.js mode gelap.
*/
const AKTUAL = "#d7ddd8", PERKIRAAN = "#5b97d6", REDAM = "#7c8680", GARIS = "rgba(232,240,234,0.08)";

export function GrafikPrakiraan({ data, hari, tinggi = 360 }: { data: Tren | null; hari: number; tinggi?: number }) {
  const ref = useRef<HTMLDivElement>(null);
  const opsi = useMemo(() => {
    if (!data || !data.aktual.length) return null;
    const aktual = data.aktual.slice(-hari);
    const tgl = [...aktual.map((d) => d.tanggal), ...data.ramalan.map((d) => d.tanggal)].map((t) => t.slice(0, 10));
    const nA = aktual.length, kosong = (n: number) => Array(n).fill(null);
    // perkiraan disambung ke titik aktual terakhir supaya garis dan kerucut berawal dari harga hari ini
    const kini = aktual[nA - 1].harga;
    const label = (v: string) => new Date(v).toLocaleDateString("id-ID", { day: "numeric", month: "short" });
    return {
      animationDuration: 700,
      textStyle: { fontFamily: "Plus Jakarta Sans", color: REDAM },
      grid: { left: 4, right: 12, top: 16, bottom: 4, containLabel: true },
      tooltip: {
        trigger: "axis", backgroundColor: "#1e2320", borderColor: GARIS, textStyle: { color: "#e9ede9", fontSize: 12 },
        axisPointer: { lineStyle: { color: "rgba(232,240,234,0.24)" } },
        formatter: (ps: { axisValue: string; seriesName: string; value: number | null }[]) => {
          const baris = ps.filter((p) => p.value != null && p.seriesName !== "bawah" && p.seriesName !== "lebar");
          const bawah = ps.find((p) => p.seriesName === "bawah")?.value;
          const lebar = ps.find((p) => p.seriesName === "lebar")?.value;
          const rentang = bawah != null && lebar != null && lebar > 0
            ? `<br/>Kisaran 80%: ${fmtRp(bawah)} sampai ${fmtRp(bawah + lebar)}` : "";
          return `${label(ps[0].axisValue)}<br/>${baris.map((p) => `${p.seriesName}: ${fmtRp(p.value!)}`).join("<br/>")}${rentang}`;
        },
      },
      xAxis: { type: "category", data: tgl, boundaryGap: false, axisLine: { lineStyle: { color: GARIS } },
               axisTick: { show: false }, axisLabel: { color: REDAM, formatter: label, hideOverlap: true } },
      yAxis: { type: "value", scale: true, splitLine: { lineStyle: { color: GARIS } },
               axisLabel: { color: REDAM, formatter: (v: number) => `${Math.round(v / 1000)}rb` } },
      series: [
        { name: "bawah", type: "line", stack: "kerucut", symbol: "none", lineStyle: { opacity: 0 },
          data: [...kosong(nA - 1), kini, ...data.ramalan.map((d) => d.bawah)] },
        { name: "lebar", type: "line", stack: "kerucut", symbol: "none", lineStyle: { opacity: 0 },
          areaStyle: { color: PERKIRAAN, opacity: 0.18 },
          data: [...kosong(nA - 1), 0, ...data.ramalan.map((d) => d.atas - d.bawah)] },
        { name: "Harga", type: "line", symbol: "none", lineStyle: { color: AKTUAL, width: 2 },
          data: [...aktual.map((d) => d.harga), ...kosong(data.ramalan.length)],
          markLine: { symbol: "none", silent: true, lineStyle: { color: "rgba(232,240,234,0.32)", type: "solid" },
                      label: { formatter: "hari ini", color: REDAM, position: "insideEndTop" },
                      data: [{ xAxis: nA - 1 }] } },
        { name: "Perkiraan", type: "line", symbol: "none", lineStyle: { color: PERKIRAAN, width: 2, type: "dashed" },
          data: [...kosong(nA - 1), kini, ...data.ramalan.map((d) => d.yhat)] },
      ],
    };
  }, [data, hari]);

  useEffect(() => {
    if (!ref.current || !opsi) return;
    const c = echarts.init(ref.current, undefined, { renderer: "canvas" });
    c.setOption(opsi);
    const ro = new ResizeObserver(() => c.resize());
    ro.observe(ref.current);
    return () => { ro.disconnect(); c.dispose(); };
  }, [opsi]);

  return <div ref={ref} style={{ height: tinggi }} role="img"
              aria-label={`Harga ${hari} hari terakhir dan perkiraan 30 hari dengan kisaran 80%`} />;
}
