"""Configuration and IDX stock universe constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass(frozen=True)
class Settings:
    """Application settings loaded from environment variables."""

    discord_token: str
    guild_id: int | None
    command_prefix: str
    log_level: str
    db_path: str

    @classmethod
    def from_env(cls) -> Settings:
        """Load settings from environment variables."""
        token = os.getenv("DISCORD_TOKEN", "").strip()
        guild_raw = os.getenv("DISCORD_GUILD_ID", "").strip()
        guild_id = int(guild_raw) if guild_raw.isdigit() else None
        prefix = os.getenv("COMMAND_PREFIX", "!").strip() or "!"
        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper() or "INFO"
        db_path = os.getenv("DB_PATH", "data/bot.db").strip() or "data/bot.db"
        return cls(
            discord_token=token,
            guild_id=guild_id,
            command_prefix=prefix,
            log_level=log_level,
            db_path=db_path,
        )


# Daftar saham populer BEI (IDX) + nama perusahaan untuk autocomplete & pencarian rentang harga
IDX_STOCK_UNIVERSE: dict[str, str] = {
    "IHSG": "Indeks Harga Saham Gabungan",
    # Perbankan & Keuangan
    "BBCA": "Bank Central Asia Tbk",
    "BBRI": "Bank Rakyat Indonesia Tbk",
    "BMRI": "Bank Mandiri Tbk",
    "BBNI": "Bank Negara Indonesia Tbk",
    "BRIS": "Bank Syariah Indonesia Tbk",
    "BBTN": "Bank Tabungan Negara Tbk",
    "BNGA": "Bank CIMB Niaga Tbk",
    "NISP": "Bank OCBC NISP Tbk",
    "BDMN": "Bank Danamon Indonesia Tbk",
    "BTPS": "Bank BTPN Syariah Tbk",
    "ARTO": "Bank Jago Tbk",
    "BBYB": "Bank Neo Commerce Tbk",
    "PNBN": "Bank Pan Indonesia Tbk",
    "BJBR": "Bank Pembangunan Daerah Jabar Banten Tbk",
    "BJTM": "Bank Pembangunan Daerah Jawa Timur Tbk",
    # Telko & Teknologi
    "TLKM": "Telkom Indonesia Tbk",
    "ISAT": "Indosat Ooredoo Hutchison Tbk",
    "EXCL": "XL Axiata Tbk",
    "MTEL": "Dayamitra Telekomunikasi Tbk",
    "TOWR": "Sarana Menara Nusantara Tbk",
    "TBIG": "Tower Bersama Infrastructure Tbk",
    "GOTO": "GoTo Gojek Tokopedia Tbk",
    "BUKA": "Bukalapak.com Tbk",
    "EMTK": "Elang Mahkota Teknologi Tbk",
    "WIFI": "Solusi Sinergi Digital Tbk",
    "WIRG": "WIR Asia Tbk",
    # Energi, Tambang & Komoditas
    "ADRO": "Alamtri Resources Indonesia Tbk",
    "PTBA": "Bukit Asam Tbk",
    "ITMG": "Indo Tambangraya Megah Tbk",
    "PGAS": "Perusahaan Gas Negara Tbk",
    "MEDC": "Medco Energi Internasional Tbk",
    "AKRA": "AKR Corporindo Tbk",
    "UNTR": "United Tractors Tbk",
    "HRUM": "Harum Energy Tbk",
    "BUMI": "Bumi Resources Tbk",
    "DEWA": "Darma Henwa Tbk",
    "ENRG": "Energi Mega Persada Tbk",
    "ELSA": "Elnusa Tbk",
    "RAJA": "Rukun Raharja Tbk",
    "ANTM": "Aneka Tambang Tbk",
    "INCO": "Vale Indonesia Tbk",
    "TINS": "Timah Tbk",
    "MDKA": "Merdeka Copper Gold Tbk",
    "MBMA": "Merdeka Battery Materials Tbk",
    "NCKL": "Trimegah Bangun Persada Tbk",
    "AMMN": "Amman Mineral Internasional Tbk",
    "BRMS": "Bumi Resources Minerals Tbk",
    "PSAB": "J Resources Asia Pasifik Tbk",
    # Konsumer, Ritel & Kesehatan
    "ASII": "Astra International Tbk",
    "ICBP": "Indofood CBP Sukses Makmur Tbk",
    "INDF": "Indofood Sukses Makmur Tbk",
    "UNVR": "Unilever Indonesia Tbk",
    "KLBF": "Kalbe Farma Tbk",
    "SIDO": "Industri Jamu & Farmasi Sido Muncul Tbk",
    "MYOR": "Mayora Indah Tbk",
    "CPIN": "Charoen Pokphand Indonesia Tbk",
    "JPFA": "Japfa Comfeed Indonesia Tbk",
    "AMRT": "Sumber Alfaria Trijaya Tbk",
    "ACES": "Aspirasi Hidup Indonesia Tbk",
    "ERAA": "Erajaya Swasembada Tbk",
    "MAPI": "Mitra Adiperkasa Tbk",
    "LPPF": "Matahari Department Store Tbk",
    "RALS": "Ramayana Lestari Sentosa Tbk",
    "CLEO": "Sariguna Primatirta Tbk",
    "HOKI": "Buyung Poetra Sembada Tbk",
    "KAEF": "Kimia Farma Tbk",
    # Properti, Konstruksi & Infrastruktur
    "BSDE": "Bumi Serpong Damai Tbk",
    "PWON": "Pakuwon Jati Tbk",
    "CTRA": "Ciputra Development Tbk",
    "SMRA": "Summarecon Agung Tbk",
    "ASRI": "Alam Sutera Realty Tbk",
    "LPKR": "Lippo Karawaci Tbk",
    "KIJA": "Kawasan Industri Jababeka Tbk",
    "DMAS": "Puradelta Lestari Tbk",
    "JSMR": "Jasa Marga Tbk",
    "PTPP": "PP (Persero) Tbk",
    "WIKA": "Wijaya Karya Tbk",
    "ADHI": "Adhi Karya Tbk",
    "WEGE": "Wijaya Karya Bangunan Gedung Tbk",
    # Industri Dasar, Transportasi & Media
    "BRPT": "Barito Pacific Tbk",
    "TPIA": "Chandra Asri Pacific Tbk",
    "INKP": "Indah Kiat Pulp & Paper Tbk",
    "TKIM": "Pabrik Kertas Tjiwi Kimia Tbk",
    "SMGR": "Semen Indonesia Tbk",
    "INTP": "Indocement Tunggal Prakarsa Tbk",
    "SMDR": "Samudera Indonesia Tbk",
    "TMAS": "Temas Tbk",
    "BIRD": "Blue Bird Tbk",
    "MNCN": "Media Nusantara Citra Tbk",
    "SCMA": "Surya Citra Media Tbk",
    "BMTR": "Global Mediacom Tbk",
}

IDX_CATEGORIES: dict[str, list[str]] = {
    "bluechip": [
        "BBCA", "BBRI", "BMRI", "BBNI", "TLKM",
        "ASII", "UNVR", "ICBP", "KLBF", "AMMN",
    ],
    "perbankan": [
        "BBCA", "BBRI", "BMRI", "BBNI", "BRIS", "BTPS", "BNGA", "NISP",
    ],
    "energi": [
        "ADRO", "PTBA", "ITMG", "PGAS", "MEDC", "AKRA", "UNTR", "HRUM",
    ],
    "telko_tech": [
        "TLKM", "ISAT", "EXCL", "GOTO", "BUKA", "EMTK", "MTEL",
    ],
    "konsumer": [
        "ICBP", "INDF", "UNVR", "KLBF", "MYOR", "SIDO", "CPIN", "AMRT",
    ],
}

IHSG_INDEX = "^JKSE"
DISCLAIMER_TEXT = (
    "Disclaimer: Analisis ini dihasilkan secara otomatis berdasarkan indikator teknikal "
    "& data historis untuk tujuan edukasi/informasi. Bukan merupakan ajakan membeli atau "
    "menjual saham (Do Your Own Research)."
)
