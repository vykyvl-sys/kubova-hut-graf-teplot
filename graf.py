import datetime as dt
import requests
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

# 1. Konfigurace pro Kubovu Huť (ČHMÚ C1KHUT01)
LAT, LON = 48.983, 13.773
STATION_CODE = "C1KHUT01"

now_utc = dt.datetime.now(dt.timezone.utc)
start_24h = now_utc - dt.timedelta(hours=24)

# Bezpečné sestavení základní URL pro Open Data ČHMÚ (odolné proti ořezání při kopírování)
chmi_base = "/".join(("https:/", "opendata.chmi.cz", "meteorology", "climate", "now"))

# 2. Dohledání přesného WSI identifikátoru stanice C1KHUT01 z metadat ČHMÚ
station_wsi = None
for d_off in (0, 1):
    m_date = (now_utc - dt.timedelta(days=d_off)).strftime("%Y%m%d")
    meta_url = "/".join((chmi_base, "metadata", f"meta1-{m_date}.json"))
    try:
        r = requests.get(meta_url, timeout=10)
        if r.status_code == 200:
            meta = r.json()
            for row in meta.get("data", {}).get("data", {}).get("values", ()):
                if STATION_CODE in row:
                    station_wsi = next(iter(row))
                    break
        if station_wsi:
            break
    except Exception as e:
        print(f"Info metadata ({m_date}): {e}")

print(f"Nalezený WSI kód pro {STATION_CODE}: {station_wsi}")

# 3. Stažení naměřených dat ČHMÚ (včerejší a dnešní soubor)
chmi_records = []
if station_wsi:
    for day_offset in (1, 0):
        day_str = (now_utc - dt.timedelta(days=day_offset)).strftime("%Y%m%d")
        data_url = "/".join((chmi_base, "data", f"10m-{station_wsi}-{day_str}.json"))
        try:
            resp = requests.get(data_url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                header = data.get("data", {}).get("data", {}).get("header", "").split(",")
                idx_dt = header.index("DT")
                idx_el = header.index("ELEMENT")
                idx_val = header.index("VAL")
                for r in data.get("data", {}).get("data", {}).get("values", ()):
                    vals = tuple(r)
                    if vals[idx_el] == "T":
                        t_utc = pd.to_datetime(vals[idx_dt], utc=True)
                        if t_utc >= start_24h:
                            chmi_records.append({
                                "time": t_utc.tz_convert("Europe/Prague"),
                                "temp_chmi": float(vals[idx_val])
                            })
            else:
                print(f"Soubor {data_url} vrátil HTTP {resp.status_code}")
        except Exception as e:
            print(f"Chyba při čtení {day_str}: {e}")

df_chmi = pd.DataFrame(chmi_records)
if not df_chmi.empty:
    df_chmi = df_chmi.drop_duplicates("time").sort_values("time")
    print(f"Načteno {len(df_chmi)} měření z ČHMÚ.")
else:
    print("Pozor: Žádná měření z ČHMÚ nebyla načtena.")

# 4. Stažení předpovědi teploty (posledních 24 h + výhled 24 h) z Open-Meteo
om_url = "/".join(("https:/", "api.open-meteo.com", "v1", "forecast"))
om_params = {
    "latitude": LAT,
    "longitude": LON,
    "hourly": "temperature_2m",
    "past_hours": 24,
    "forecast_hours": 24,
    "timezone": "Europe/Prague",
}
om_data = requests.get(om_url, params=om_params, timeout=10).json()
hourly = om_data.get("hourly", {})

df_pred = pd.DataFrame({
    "time": pd.to_datetime(hourly.get("time")).tz_localize("Europe/Prague"),
    "temp_pred": hourly.get("temperature_2m"),
})

# 5. Vykreslení srovnávacího grafu
plt.figure(figsize=(12, 6))
plt.plot(
    df_pred.get("time"),
    df_pred.get("temp_pred"),
    label="Předpověď (model Open-Meteo)",
    color="#ff7f0e",
    linestyle="--",
    marker="o",
    markersize=4,
)

if not df_chmi.empty:
    plt.plot(
        df_chmi.get("time"),
        df_chmi.get("temp_chmi"),
        label="Skutečnost (ČHMÚ Kubova Huť)",
        color="#1f77b4",
        linewidth=2.2,
    )

now_local = pd.Timestamp.now(tz="Europe/Prague")
plt.axvline(now_local, color="gray", linestyle=":", linewidth=1.5, label="Teď")
plt.axhline(0, color="black", linewidth=0.8, alpha=0.4)

plt.title(f"Kubova Huť ({STATION_CODE}) – Naměřená teplota vs. předpověď ({now_local.strftime('%d. %m. %Y %H:%M')})", fontsize=13)
plt.ylabel("Teplota vzduchu (°C)")
plt.grid(True, linestyle="--", alpha=0.5)
plt.legend()
plt.gca().xaxis.set_major_formatter(mdates.DateFormatter("%d.%m. %H:%M", tz=now_local.tz))
plt.gcf().autofmt_xdate()
plt.tight_layout()

plt.savefig("kubova_hut_teploty.png", dpi=150)
