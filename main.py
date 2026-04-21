from fastapi import FastAPI, Query
from fastapi.responses import JSONResponse
import httpx
from datetime import datetime
import logging
import re
import sqlite3
import os

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Kariyer.net Job Scraper API",
    description="kariyer.net üzerinden iş ilanlarını çeken ve arşivleyen API",
    version="5.0.0"
)

# --- VERİTABANI YOLU ---
# Render.com'da /data klasörü kalıcı disk olarak mount edilir.
# Lokalde ise mevcut klasörde oluşturulur.
DATA_DIR = os.environ.get("DATA_DIR", ".")
DB_DOSYASI = os.path.join(DATA_DIR, "ilanlar.db")


def veritabani_olustur():
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_DOSYASI)
    cursor = conn.cursor()
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS ilanlar (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            link         TEXT UNIQUE,
            baslik       TEXT,
            sirket       TEXT,
            sehir        TEXT,
            tarih        TEXT,
            kelime       TEXT,
            kayit_zamani TEXT
        )
    """)
    conn.commit()
    conn.close()
    logger.info(f"Veritabanı hazır: {DB_DOSYASI}")


def ilanlari_kaydet(ilanlar: list[dict], kelime: str) -> dict:
    conn = sqlite3.connect(DB_DOSYASI)
    cursor = conn.cursor()
    yeni = 0
    atla = 0
    for ilan in ilanlar:
        try:
            cursor.execute("""
                INSERT INTO ilanlar (link, baslik, sirket, sehir, tarih, kelime, kayit_zamani)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                ilan["link"],
                ilan["baslik"],
                ilan["sirket"],
                ilan["sehir"],
                ilan["tarih"],
                kelime,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ))
            yeni += 1
        except sqlite3.IntegrityError:
            atla += 1
    conn.commit()
    conn.close()
    return {"yeni_kaydedilen": yeni, "zaten_mevcut": atla}


@app.on_event("startup")
def startup():
    veritabani_olustur()


BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9",
}

SEARCH_API_URL = "https://candidatesearchapigateway.kariyer.net/search"


async def token_al(client: httpx.AsyncClient) -> str | None:
    try:
        r = await client.get(
            "https://www.kariyer.net/is-ilanlari?q=python",
            headers=BROWSER_HEADERS, timeout=15
        )
        match = re.search(r'"accessToken"\s*:\s*"([^"]+)"', r.text)
        if match:
            return match.group(1)
        return None
    except Exception as e:
        logger.error(f"Token alınırken hata: {e}")
        return None


@app.get("/")
def ana_sayfa():
    return {
        "mesaj": "Kariyer.net Job Scraper & Arşiv API'ye hoş geldiniz!",
        "uç_noktalar": {
            "/ilanlar?kelime=python": "İlan çek ve arşivle",
            "/arsiv": "Tüm arşivi listele",
            "/arsiv?kelime=python": "Arşivi kelimeye göre filtrele",
            "/arsiv/istatistik": "Arşiv istatistiklerini gör",
            "/arsiv/sil": "Tüm arşivi sil (dikkatli!)",
        }
    }


@app.get("/ilanlar")
async def ilanlari_getir(
    kelime: str = Query(..., description="Aranacak kelime"),
    sayfa: int = Query(1, ge=1, le=50, description="Sayfa numarası")
):
    async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
        token = await token_al(client)

        headers = {
            "User-Agent": BROWSER_HEADERS["User-Agent"],
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "tr-TR,tr;q=0.9",
            "Content-Type": "application/json",
            "Origin": "https://www.kariyer.net",
            "Referer": f"https://www.kariyer.net/is-ilanlari?q={kelime}",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"

        payload = {
            "memberId": 0,
            "currentPage": sayfa,
            "size": 20,
            "url": f"is-ilanlari?q={kelime}",
            "calculateHiddenJobCount": True,
        }

        try:
            response = await client.post(SEARCH_API_URL, json=payload, headers=headers)
            response.raise_for_status()
            veri = response.json()
        except httpx.TimeoutException:
            return JSONResponse(status_code=504, content={"hata": "Zaman Aşımı"})
        except httpx.HTTPStatusError as e:
            return JSONResponse(status_code=e.response.status_code, content={
                "hata": f"HTTP {e.response.status_code} Hatası",
                "detay": e.response.text[:800]
            })
        except Exception as e:
            return JSONResponse(status_code=500, content={"hata": str(e)})

    try:
        ham_ilanlar = veri["data"]["jobs"]["items"]
        toplam = veri["data"].get("totalJobCount", len(ham_ilanlar))
    except (KeyError, TypeError) as e:
        return JSONResponse(status_code=500, content={
            "hata": "Veri Yapısı Hatası",
            "detay": str(e),
            "ham_yanit": str(veri)[:1000]
        })

    ilanlar = []
    for ilan in ham_ilanlar:
        job_url = ilan.get("jobUrl", "")
        ilanlar.append({
            "baslik": ilan.get("title", "Belirtilmemiş"),
            "sirket": ilan.get("companyName", "Gizli Firma"),
            "sehir":  ilan.get("locationText", "Belirtilmemiş"),
            "tarih":  ilan.get("postingDate", "Belirtilmemiş"),
            "link":   f"https://www.kariyer.net{job_url}" if job_url else "Belirtilmemiş",
        })

    kayit_sonucu = ilanlari_kaydet(ilanlar, kelime)

    return {
        "durum": "başarılı",
        "kelime": kelime,
        "sayfa": sayfa,
        "sayfadaki_ilan_sayisi": len(ilanlar),
        "toplam_ilan_kariyer": toplam,
        "veritabani": {
            "yeni_kaydedilen": kayit_sonucu["yeni_kaydedilen"],
            "zaten_arsivde":   kayit_sonucu["zaten_mevcut"],
        },
        "zaman": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "ilanlar": ilanlar
    }


@app.get("/arsiv")
def arsivi_listele(
    kelime: str = Query(None, description="Opsiyonel: Kelimeye göre filtrele"),
    limit: int = Query(50, ge=1, le=500),
    sayfa: int = Query(1, ge=1)
):
    conn = sqlite3.connect(DB_DOSYASI)
    conn.row_factory = sqlite3.Row
    cursor = conn.cursor()
    offset = (sayfa - 1) * limit

    if kelime:
        cursor.execute("""
            SELECT baslik, sirket, sehir, tarih, link, kelime, kayit_zamani
            FROM ilanlar WHERE kelime LIKE ? OR baslik LIKE ?
            ORDER BY id DESC LIMIT ? OFFSET ?
        """, (f"%{kelime}%", f"%{kelime}%", limit, offset))
    else:
        cursor.execute("""
            SELECT baslik, sirket, sehir, tarih, link, kelime, kayit_zamani
            FROM ilanlar ORDER BY id DESC LIMIT ? OFFSET ?
        """, (limit, offset))

    satirlar = cursor.fetchall()

    if kelime:
        cursor.execute(
            "SELECT COUNT(*) FROM ilanlar WHERE kelime LIKE ? OR baslik LIKE ?",
            (f"%{kelime}%", f"%{kelime}%")
        )
    else:
        cursor.execute("SELECT COUNT(*) FROM ilanlar")
    toplam = cursor.fetchone()[0]
    conn.close()

    return {
        "durum": "başarılı",
        "filtre": kelime or "yok",
        "toplam_arsiv": toplam,
        "sayfa": sayfa,
        "gosterilen": len(satirlar),
        "ilanlar": [dict(s) for s in satirlar]
    }


@app.get("/arsiv/istatistik")
def arsiv_istatistik():
    conn = sqlite3.connect(DB_DOSYASI)
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*) FROM ilanlar")
    toplam = cursor.fetchone()[0]

    cursor.execute("SELECT kelime, COUNT(*) FROM ilanlar GROUP BY kelime ORDER BY 2 DESC LIMIT 10")
    kelimeler = [{"kelime": r[0], "adet": r[1]} for r in cursor.fetchall()]

    cursor.execute("SELECT sehir, COUNT(*) FROM ilanlar GROUP BY sehir ORDER BY 2 DESC LIMIT 10")
    sehirler = [{"sehir": r[0], "adet": r[1]} for r in cursor.fetchall()]

    cursor.execute("SELECT sirket, COUNT(*) FROM ilanlar GROUP BY sirket ORDER BY 2 DESC LIMIT 10")
    sirketler = [{"sirket": r[0], "adet": r[1]} for r in cursor.fetchall()]

    cursor.execute("SELECT MIN(kayit_zamani), MAX(kayit_zamani) FROM ilanlar")
    zaman = cursor.fetchone()
    conn.close()

    return {
        "toplam_arsivlenen_ilan": toplam,
        "ilk_kayit": zaman[0],
        "son_kayit": zaman[1],
        "en_cok_aranan_kelimeler": kelimeler,
        "en_cok_ilan_veren_sehirler": sehirler,
        "en_cok_ilan_veren_sirketler": sirketler,
    }


@app.delete("/arsiv/sil")
def arsivi_sil():
    conn = sqlite3.connect(DB_DOSYASI)
    cursor = conn.cursor()
    cursor.execute("DELETE FROM ilanlar")
    silinen = cursor.rowcount
    conn.commit()
    conn.close()
    return {"durum": "silindi", "silinen_ilan_sayisi": silinen}
