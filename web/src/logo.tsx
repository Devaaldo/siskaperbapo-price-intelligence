/*
Tanda Pantau Harga Jatim: atap tenda lapak pasar bergelombang (tempat harga dicatat) di atas garis tren
harga yang naik. Satu warna latar hijau tua, atap putih, garis tren kuning padi sebagai satu aksen.
Versi yang sama dipakai sebagai favicon (public/favicon.svg).
*/
export function Logo({ ukuran = 32 }: { ukuran?: number }) {
  return (
    <svg width={ukuran} height={ukuran} viewBox="0 0 32 32" aria-hidden="true" className="logo">
      <rect width="32" height="32" rx="8" fill="#2f5d46" />
      <path d="M6 8h20v4a2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0 2.5 2.5 0 0 1-5 0z" fill="#ffffff" />
      <path d="M8.5 12v4M23.5 12v4" stroke="#ffffff" strokeWidth="1.4" strokeLinecap="round" opacity="0.55" />
      <polyline className="logo-tren" points="7.5,24.5 12.5,20 16.5,22 24.5,15.5" fill="none" stroke="#f2c14e"
                strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" pathLength={1} />
      <circle className="logo-titik" cx="24.5" cy="15.5" r="2" fill="#f2c14e" />
    </svg>
  );
}
