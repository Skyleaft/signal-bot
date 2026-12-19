# IDX Signal Bot — Discord Bot Analisis Saham Indonesia (BEI)

Bot Discord untuk analisis teknikal & ringkasan fundamental saham Indonesia (BEI/IDX) dengan rekomendasi **BUY / SELL / HOLD**, level Support/Resistance, Target Price, Stop Loss, serta grafik teknikal otomatis.

## Fitur Utama

- **`/analisis <kode_saham> [periode]`** — Analisis lengkap saham BEI (contoh: `BBCA`, `BBRI`, `TLKM`, `IHSG`) dengan **autocomplete** kode saham, skor sinyal, rekomendasi (`STRONG BUY`, `BUY`, `HOLD`, `SELL`, `STRONG SELL`), RSI, MA Cross 9/26, MACD, Bollinger Bands, Support/Resistance, Target Price, Stop Loss, ringkasan PER/PBV/Market Cap, serta grafik PNG.
- **`/cari_harga <harga_min> <harga_max> [periode]`** — Cari saham BEI pada rentang harga tertentu (misal `100` s/d `200`), urutkan berdasarkan sinyal terkuat, dan tampilkan analisis lengkap + grafik kandidat teratas.
- **`/ihsg`** — Ringkasan kondisi IHSG (`^JKSE`) beserta pantauan saham blue chip utama (`BBCA`, `BBRI`, `BMRI`, `TLKM`, `ASII`).
- **`/screener <kategori>`** — Scan sinyal `BUY` / `SELL` / `HOLD` untuk daftar saham populer berdasarkan kategori (`bluechip`, `perbankan`, `energi`, `telko_tech`, `konsumer`).
- **`/bandingkan <saham1> <saham2>`** — Perbandingan dua saham BEI secara berdampingan (mendukung **autocomplete**).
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
