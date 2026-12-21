# IDX Signal Bot — Discord Bot Analisis Saham Indonesia (BEI)

Bot Discord untuk analisis teknikal & ringkasan fundamental saham Indonesia (BEI/IDX) dengan rekomendasi **BUY / SELL / HOLD**, level Support/Resistance, Target Price, Stop Loss, serta grafik teknikal otomatis.

## Fitur Utama

- **`/analisis <kode_saham> [periode]`** — Analisis lengkap saham BEI (contoh: `BBCA`, `BBRI`, `TLKM`, `IHSG`) dengan **autocomplete** kode saham, skor sinyal, rekomendasi (`STRONG BUY`, `BUY`, `HOLD`, `SELL`, `STRONG SELL`), RSI, MFI (14), OBV (Akumulasi/Distribusi), MA Cross 9/26, MACD, Bollinger Bands, Support/Resistance, Target Price & Stop Loss sesuai **fraksi harga (tick size) BEI**, ringkasan PER/PBV/Market Cap, serta grafik PNG.
- **`/cari_harga <harga_min> <harga_max> [periode] [filter_sinyal]`** — Cari saham BEI pada rentang harga tertentu (misal `100` s/d `200`) dengan opsi filter (`semua`, `buy_only`, `sell_only`, `oversold`, `volume_tinggi`), lalu tampilkan analisis lengkap + grafik kandidat teratas.
- **`/screener <kategori> [filter_sinyal]`** — Scan sinyal `BUY` / `SELL` / `HOLD` untuk daftar saham populer berdasarkan kategori (`bluechip`, `perbankan`, `energi`, `telko_tech`, `konsumer`) dan filter sinyal.
- **`/bsjp [kategori] [harga_min] [harga_max] [skor_min]`** — Screener **BSJP (Beli Sore Jual Pagi)** berdasarkan penguatan harian sehat, penutupan dekat High, lonjakan volume, tren MA 9/26, momentum RSI/MACD, serta akumulasi OBV lengkap dengan level Entry, TP/SL ketat (fraksi BEI), dan grafik kandidat teratas.
- **`/bandingkan <saham1> <saham2>`** — Perbandingan dua saham BEI secara berdampingan (mendukung **autocomplete**).
- **`/kalkulator_lot <modal> <risiko_persen> <kode_saham> [harga_beli]`** — Hitung jumlah lot maksimal BEI (1 lot = 100 lembar) sesuai batas risiko, Stop Loss, dan fraksi harga resmi BEI.
- **`/backtest <kode_saham> [periode]`** — Uji performa historis strategi **MA Cross 9/26 + RSI** (win rate, total return vs buy & hold, dan max drawdown).
- **`/watchlist tambah|hapus|cek`** — Simpan dan pantau daftar saham pilihan Anda secara persisten di SQLite.
- **`/alert_tambah|alert_daftar|alert_hapus`** — Pasang notifikasi harga otomatis (dicek berkala oleh background task bot).
- **`/jadwal_harian`** — Aktifkan ringkasan pasar BEI & sinyal BSJP otomatis setiap pukul **09:05 WIB**, **15:35 WIB (BSJP)**, & **16:15 WIB** (Senin–Jumat) ke channel pilihan.
- **`/ihsg`** — Ringkasan kondisi IHSG (`^JKSE`) beserta pantauan saham blue chip utama (`BBCA`, `BBRI`, `BMRI`, `TLKM`, `ASII`).
- **`/bantuan`** — Panduan singkat perintah bot.

## Persiapan & Konfigurasi

1. Buat aplikasi dan bot di [Discord Developer Portal](https://discord.com/developers/applications).
2. Salin **Bot Token** dan undang bot ke server Discord Anda dengan scope `bot` + `applications.commands` (permission: `Send Messages`, `Embed Links`, `Attach Files`).
3. Salin file `.env.example` menjadi `.env` dan isi token Anda:

```bash
cp .env.example .env
```

Edit `.env`:
```env
DISCORD_TOKEN=token_bot_discord_anda
DISCORD_GUILD_ID=
LOG_LEVEL=INFO
```

> **Tips:** Isi `DISCORD_GUILD_ID` dengan ID server Discord Anda saat testing agar slash command muncul secara instan. Jika dikosongkan, command akan disinkronkan secara global (bisa memakan waktu hingga 1 jam).

## Deployment dengan Docker Compose (Disarankan)

Jalankan perintah berikut di direktori proyek:

```bash
docker compose up -d --build
```

Untuk melihat log bot:
```bash
docker compose logs -f
```

Untuk menghentikan bot:
```bash
docker compose down
```

## Menjalankan Secara Lokal (Tanpa Docker)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m src.bot
```

## Disclaimer

Analisis dan sinyal `BUY` / `SELL` / `HOLD` dihasilkan secara otomatis dari indikator teknikal dan data historis Yahoo Finance untuk tujuan informasi dan edukasi. **Bukan merupakan saran investasi atau ajakan membeli/menjual saham (Do Your Own Research).**
