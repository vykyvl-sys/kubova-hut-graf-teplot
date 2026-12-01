import datetime as dt
import itertools
import math
import re
import requests
import pandas as pd
import matplotlib.pyplot as plt
import matplotlib.dates as mdates

LAT, LON = 48.983, 13.773
STATION_CODE = "C1KHUT01"
SNOW_FALLBACK_CODE = "C1CHUR01"

now_utc = dt.datetime.now(dt.timezone.utc)
now_local = pd.Timestamp.now(tz="Europe/Prague")

x_start = (now_local - pd.Timedelta(days=1)).floor("D")
x_end = now_local + pd.Timedelta(hours=72)

proto = "https:" + "//"
chmi_host = ".".join(("opendata", "chmi", "cz"))
chmi_base = proto + "/".join((chmi_host, "meteorology", "climate", "now"))

def get_item(seq, idx):
    return next(itertools.islice(seq, idx, idx + 1))

def temp_color(val):
    return "#0044cc" if val < 0 else "#cc0000"

def calc_wet_bulb(t_c, rh):
    return (
        t_c * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(t_c + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * (rh ** 1.5) * math.atan(0.023101 * rh)
        - 4.686035
    )


def wind_arrow(deg):
    smer_odkud = ("S", "SV", "V", "JV", "J", "JZ", "Z", "SZ")
    sipka_kam = ("↓", "↙", "←", "↖", "↑", "↗", "→", "↘")
    idx = int(((deg + 22.5) % 360) // 45)
    return f"{get_item(smer_odkud, idx)} {get_item(sipka_kam, idx)}"


def find_wsi(code):
    for d_off in (0, 1):
        m_date = (now_utc - dt.timedelta(days=d_off)).strftime("%Y%m%d")
        meta_url = "/".join((chmi_base, "metadata", f"meta1-{m_date}.json"))
        try:
            r = requests.get(meta_url, timeout=10)
            if r.status_code == 200:
                meta = r.json()
                for row in meta.get("data", {}).get("data", {}).get("values", ()):
                    if code in row:
                        return get_item(row, 0)
        except Exception:
            pass
    return None

station_wsi = find_wsi(STATION_CODE)
churanov_wsi = find_wsi(SNOW_FALLBACK_CODE)

temp_records = list()
hum_records = list()
rain_records = list()
snow_depth_records = list()
wind_spd_records = list()
wind_dir_records = list()

def read_chmi_files(wsi, prefix, elements, target_snow_list=None):
    if not wsi:
        return
    for day_offset in (1, 0):
        day_str = (now_local - pd.Timedelta(days=day_offset)).strftime("%Y%m%d")
        data_url = "/".join((chmi_base, "data", f"{prefix}-{wsi}-{day_str}.json"))
        try:
            resp = requests.get(data_url, timeout=10)
            if resp.status_code == 200:
                data = resp.json()
                header = data.get("data", {}).get("data", {}).get("header", "").split(",")
                idx_dt = header.index("DT")
                idx_el = header.index("ELEMENT")
                idx_val = header.index("VAL")
                for r in data.get("data", {}).get("data", {}).get("values", ()):
                    el = get_item(r, idx_el)
                    if el in elements:
                        t_local = pd.to_datetime(get_item(r, idx_dt), utc=True).tz_convert("Europe/Prague")
                        if t_local >= x_start:
                            val_float = float(get_item(r, idx_val))
                            if el == "T":
                                temp_records.append({"time": t_local, "temp_chmi": val_float})
                            elif el == "H":
                                hum_records.append({"time": t_local, "hum_chmi": val_float})
                            elif el == "SRA10M":
                                rain_records.append({"time": t_local, "rain_chmi": val_float})
                            elif el == "F":
                                wind_spd_records.append({"time": t_local, "wind_chmi": val_float})
                            elif el == "D":
                                wind_dir_records.append({"time": t_local, "dir_chmi": val_float})
                            elif el in ("SCE", "SNH") and val_float >= 0 and target_snow_list is not None:
                                target_snow_list.append({"time": t_local, "snow_cm": val_float})
        except Exception:
            pass

read_chmi_files(station_wsi, "10m", ("T", "H", "SRA10M", "F", "D", "SCE", "SNH"), snow_depth_records)
if not snow_depth_records:
    read_chmi_files(station_wsi, "1h", ("SCE", "SNH"), snow_depth_records)
if not snow_depth_records:
    read_chmi_files(churanov_wsi, "1h", ("SCE", "SNH"), snow_depth_records)
if not snow_depth_records:
    read_chmi_files(churanov_wsi, "10m", ("SCE", "SNH"), snow_depth_records)

df_temp = pd.DataFrame(temp_records).drop_duplicates("time").sort_values("time") if temp_records else pd.DataFrame()
df_hum = pd.DataFrame(hum_records).drop_duplicates("time").sort_values("time") if hum_records else pd.DataFrame()
df_rain_h = pd.DataFrame(rain_records).drop_duplicates("time").set_index("time").resample("1h", label="right", closed="right").sum().reset_index() if rain_records else pd.DataFrame()
df_snow_cm = pd.DataFrame(snow_depth_records).drop_duplicates("time").sort_values("time") if snow_depth_records else pd.DataFrame()
df_wind = pd.DataFrame(wind_spd_records).drop_duplicates("time").sort_values("time") if wind_spd_records else pd.DataFrame()
df_wdir = pd.DataFrame(wind_dir_records).drop_duplicates("time").sort_values("time") if wind_dir_records else pd.DataFrame()

ski_temp = None
ski_hum = None
try:
    cf_host = ".".join(("kubovka-proxy", "vykyvl", "workers", "dev"))
    cf_url = "https:" + "//" + cf_host + "/"
    r_cf = requests.get(cf_url, timeout=15)
    print("SKOLA CF STAV:", r_cf.status_code, r_cf.text)
    if r_cf.status_code == 200:
        d_cf = r_cf.json()
        ski_temp = d_cf.get("temp")
        ski_hum = d_cf.get("hum")
except Exception as e_cf:
    print("SKOLA CF CHYBA:", e_cf)


import json
import os
import time

df_wb_chmi = pd.DataFrame()
if not df_temp.empty and not df_hum.empty:
    df_th = pd.merge_asof(df_temp, df_hum, on="time", direction="nearest", tolerance=pd.Timedelta(minutes=15)).dropna()
    if not df_th.empty:
        df_th = df_th.assign(wb_chmi=df_th.apply(lambda r: calc_wet_bulb(float(r.get("temp_chmi")), float(r.get("hum_chmi"))), axis=1))
        df_wb_chmi = df_th


om_host = ".".join(("api", "open-meteo", "com"))
om_url = proto + "/".join((om_host, "v1", "forecast"))
om_params = {
    "latitude": LAT,
    "longitude": LON,
    "hourly": "temperature_2m,relative_humidity_2m,precipitation,snowfall,wind_speed_10m,wind_direction_10m",
    "wind_speed_unit": "ms",
    "past_hours": 48,
    "forecast_hours": 72,
    "timezone": "Europe/Prague",
}
headers = {"User-Agent": "KubovaHutGraf/1.0"}

hourly = {}
for pokus in (1, 2):
    try:
        resp_om = requests.get(om_url, params=om_params, headers=headers, timeout=15)
        if resp_om.status_code == 200:
            hourly = resp_om.json().get("hourly", {})
            if hourly and hourly.get("time"):
                break
    except Exception:
        time.sleep(2)

# Záložní zdroj předpovědi (Yr.no), pokud Open-Meteo neodpovídá
if not hourly or not hourly.get("time"):
    try:
        yr_host = ".".join(("api", "met", "no"))
        yr_url = proto + "/".join((yr_host, "weatherapi", "locationforecast", "2.0", "compact"))
        resp_yr = requests.get(yr_url, params={"lat": LAT, "lon": LON}, headers=headers, timeout=15)
        if resp_yr.status_code == 200:
            ts_list = resp_yr.json().get("properties", {}).get("timeseries", ())
            t_arr, temp_arr, hum_arr, rain_arr, snow_arr, wind_arr, dir_arr = list(), list(), list(), list(), list(), list(), list()
            for item in ts_list:
                t_str = item.get("time")
                inst = item.get("data", {}).get("instant", {}).get("details", {})
                n1h = item.get("data", {}).get("next_1_hours", {}).get("details", {})
                tp = float(inst.get("air_temperature", 0.0))
                pr = float(n1h.get("precipitation_amount", 0.0))
                t_arr.append(t_str)
                temp_arr.append(tp)
                hum_arr.append(float(inst.get("relative_humidity", 80.0)))
                rain_arr.append(pr)
                snow_arr.append(pr if tp <= 0.5 else 0.0)
                wind_arr.append(float(inst.get("wind_speed", 0.0)))
                dir_arr.append(float(inst.get("wind_from_direction", 0.0)))
            if t_arr:
                hourly = {
                    "time": t_arr,
                    "temperature_2m": temp_arr,
                    "relative_humidity_2m": hum_arr,
                    "precipitation": rain_arr,
                    "snowfall": snow_arr,
                    "wind_speed_10m": wind_arr,
                    "wind_direction_10m": dir_arr,
                }
    except Exception:
        pass

df_old = pd.DataFrame()
if os.path.exists("predpoved_zaloha.json"):
    try:
        with open("predpoved_zaloha.json", "r", encoding="utf-8") as f:
            old_h = json.load(f)
        if old_h and old_h.get("time"):
            t_old = pd.to_datetime(old_h.get("time"))
            t_old = t_old.tz_localize("Europe/Prague") if t_old.tz is None else t_old.tz_convert("Europe/Prague")
            df_old = pd.DataFrame({
                "time": t_old,
                "temp_pred": old_h.get("temperature_2m"),
                "hum_pred": old_h.get("relative_humidity_2m"),
                "rain_pred": old_h.get("precipitation"),
                "snow_pred": old_h.get("snowfall"),
                "wind_pred": old_h.get("wind_speed_10m"),
                "wdir_pred": old_h.get("wind_direction_10m"),
            })
    except Exception:
        pass

if hourly and hourly.get("time"):
    t_series = pd.to_datetime(hourly.get("time"))
    t_series = t_series.tz_localize("Europe/Prague") if t_series.tz is None else t_series.tz_convert("Europe/Prague")
    df_new = pd.DataFrame({
        "time": t_series,
        "temp_pred": hourly.get("temperature_2m"),
        "hum_pred": hourly.get("relative_humidity_2m"),
        "rain_pred": hourly.get("precipitation"),
        "snow_pred": hourly.get("snowfall"),
        "wind_pred": hourly.get("wind_speed_10m"),
        "wdir_pred": hourly.get("wind_direction_10m"),
    })
    df_pred = pd.concat((df_old, df_new)).drop_duplicates("time", keep="last").sort_values("time") if not df_old.empty else df_new
elif not df_old.empty:
    df_pred = df_old
else:
    df_pred = pd.DataFrame({
        "time": pd.date_range(x_start, x_end, freq="1h"),
        "temp_pred": 0.0,
        "hum_pred": 80.0,
        "rain_pred": 0.0,
        "snow_pred": 0.0,
        "wind_pred": 0.0,
        "wdir_pred": 0.0,
    })

df_pred = df_pred.query("time >= @x_start and time <= @x_end")

# Uložení kompletní sloučené historie + předpovědi do zálohy
try:
    with open("predpoved_zaloha.json", "w", encoding="utf-8") as f:
        json.dump({
            "time": df_pred.get("time").dt.strftime("%Y-%m-%dT%H:%M").tolist(),
            "temperature_2m": df_pred.get("temp_pred").tolist(),
            "relative_humidity_2m": df_pred.get("hum_pred").tolist(),
            "precipitation": df_pred.get("rain_pred").tolist(),
            "snowfall": df_pred.get("snow_pred").tolist(),
            "wind_speed_10m": df_pred.get("wind_pred").tolist(),
            "wind_direction_10m": df_pred.get("wdir_pred").tolist(),
        }, f)
except Exception:
    pass

df_pred = df_pred.assign(wb_pred=df_pred.apply(lambda r: calc_wet_bulb(float(r.get("temp_pred")), float(r.get("hum_pred"))), axis=1))


fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(15, 11), sharex=True, gridspec_kw={"height_ratios": (2.1, 1.1, 1.3)})

# 1. panel: Teplota
t_vals_min = float(df_pred.get("temp_pred").min())
t_vals_max = float(df_pred.get("temp_pred").max())
if not df_temp.empty:
    t_vals_min = min(t_vals_min, float(df_temp.get("temp_chmi").min()))
    t_vals_max = max(t_vals_max, float(df_temp.get("temp_chmi").max()))

ax1.axhspan(0, 60, facecolor="#ff4d4d", alpha=0.07, zorder=0)
ax1.axhspan(-60, 0, facecolor="#3399ff", alpha=0.08, zorder=0)

ax1.plot(df_pred.get("time"), df_pred.get("temp_pred"), label="Předpověď teploty", color="#ff7f0e", linestyle="--", marker="o", markersize=2.5)
if not df_temp.empty:
    ax1.plot(df_temp.get("time"), df_temp.get("temp_chmi"), label="Skutečná teplota", color="#1f77b4", linewidth=2.2)

# Křivka mokrého teploměru (Wet-Bulb) + hranice zasněžování -2.8 °C
ax1.plot(df_pred.get("time"), df_pred.get("wb_pred"), label="Mokrý teploměr (předpověď)", color="#00acc1", linestyle=":", linewidth=1.6)
if not df_wb_chmi.empty:
    ax1.plot(df_wb_chmi.get("time"), df_wb_chmi.get("wb_chmi"), label="Mokrý teploměr (skutečný)", color="#00838f", linestyle="-.", linewidth=1.8)
    last_wb = df_wb_chmi.tail(1).squeeze()
    v_wb = float(last_wb.get("wb_chmi"))
    ax1.annotate(f"MT: {v_wb:.1f}°", xy=(last_wb.get("time"), v_wb), xytext=(7, -14), textcoords="offset points", ha="left", va="top", fontsize=10, fontweight="bold", color="#006064", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#00838f", alpha=0.9))

ax1.axhline(-2.8, color="#00838f", linestyle="--", linewidth=1.2, alpha=0.85)
ax1.text(x_start + pd.Timedelta(minutes=30), -2.65, "Zasněžování -2,8 °C", fontsize=8.5, fontweight="bold", color="#006064")
ax1.fill_between(df_pred.get("time"), df_pred.get("wb_pred"), -2.8, where=(df_pred.get("wb_pred") <= -2.8), color="#00bcd4", alpha=0.14, interpolate=True)

# Výpočet počtu hodin pro zasněžování v předpovědi (od teď dopředu)
df_fut = df_pred.query("time >= @now_local")
hodiny_celkem = int((df_fut.get("wb_pred") <= -2.8).sum())

nejblizsi_okno = 0
aktualni_rada = 0
uz_zacalo = False
for val_wb in df_fut.get("wb_pred"):
    if float(val_wb) <= -2.8:
        aktualni_rada += 1
        uz_zacalo = True
    elif uz_zacalo:
        break
nejblizsi_okno = aktualni_rada

text_snih = f"Zasněžování (≤ -2,8 °C): {hodiny_celkem} h"
if nejblizsi_okno > 0:
    text_snih += f" (nejbližší: {nejblizsi_okno} h v kuse)"

ax1.text(
    0.99, 0.96, text_snih,
    transform=ax1.transAxes,
    ha="right", va="top",
    fontsize=10, fontweight="bold",
    color="#004d40",
    bbox=dict(boxstyle="round,pad=0.3", fc="#e0f7fa", ec="#00838f", lw=1.3, alpha=0.92),
)


for _, row in df_pred.iterrows():
    t_pt = row.get("time")
    val_pt = float(row.get("temp_pred"))
    if t_pt > now_local + pd.Timedelta(hours=2) and t_pt.hour in (0, 6, 12, 18):
        ax1.annotate(f"{val_pt:.1f}°", xy=(t_pt, val_pt), xytext=(0, 8), textcoords="offset points", ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=temp_color(val_pt))

if not df_temp.empty:
    last_row = df_temp.tail(1).squeeze()
    t_last = last_row.get("time")
    v_last = float(last_row.get("temp_chmi"))
    c_last = temp_color(v_last)
    ax1.annotate(f"{v_last:.1f}°", xy=(t_last, v_last), xytext=(7, 4), textcoords="offset points", ha="left", va="bottom", fontsize=12, fontweight="bold", color=c_last, bbox=dict(boxstyle="round,pad=0.25", fc="white", ec=c_last, lw=1.5, alpha=0.9))
    for _, row in df_temp.iterrows():
        t_pt = row.get("time")
        val_pt = float(row.get("temp_chmi"))
        if t_pt.minute == 0 and t_pt.hour in (0, 6, 12, 18) and abs((t_last - t_pt).total_seconds()) > 7200:
            ax1.annotate(f"{val_pt:.1f}°", xy=(t_pt, val_pt), xytext=(0, 8), textcoords="offset points", ha="center", va="bottom", fontsize=10.5, fontweight="bold", color=temp_color(val_pt))

ax1.axvline(now_local, color="red", linestyle=":", linewidth=1.8, label="Teď")
if ski_temp is not None:
    ax1.scatter((now_local,), (ski_temp,), color="#d62728", marker="D", s=45, zorder=6, label=f"Škola ({ski_temp:.1f}°)")
    popis_skola = f"Škola: {ski_temp:.1f}°"
    if ski_hum is not None:
        wb_skola = calc_wet_bulb(float(ski_temp), float(ski_hum))
        popis_skola += f" (MT {wb_skola:.1f}°)"
    ax1.annotate(
        popis_skola,
        xy=(now_local, ski_temp),
        xytext=(7, -14),
        textcoords="offset points",
        ha="left",
        va="top",
        fontsize=10.5,
        fontweight="bold",
        color=temp_color(ski_temp),
        bbox=dict(boxstyle="round,pad=0.22", fc="#fff8f8", ec="#d62728", lw=1.2, alpha=0.92),
    )


ax1.axhline(0, color="#333333", linewidth=1.0, alpha=0.6)
ax1.text(x_start + pd.Timedelta(minutes=30), 0.15, "0 °C", fontsize=9, color="#333333", alpha=0.8)
ax1.set_ylim(min(-1.5, t_vals_min - 2.0), max(1.5, t_vals_max + 2.5))
ax1.set_title(f"Kubova Huť – {now_local.strftime('%d. %m. %Y %H:%M')}", fontsize=14, fontweight="bold", pad=22)
ax1.yaxis.set_visible(False)
ax1.grid(True, axis="x", linestyle="--", alpha=0.5)
ax1.legend(loc="upper left")
ax1.xaxis.set_major_locator(mdates.HourLocator(byhour=(0, 6, 12, 18), tz=now_local.tz))
ax1.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=now_local.tz))
ax1.tick_params(axis="x", labelbottom=True, labelsize=9)

# 2. panel: Srážky + Sníh
bar_width = pd.Timedelta(minutes=25)
ax2.bar(df_pred.get("time") + pd.Timedelta(minutes=12), df_pred.get("rain_pred"), width=bar_width, label="Předpověď srážek (mm/h)", color="#ffbb78", edgecolor="#ff7f0e")
if not df_rain_h.empty:
    ax2.bar(df_rain_h.get("time") - pd.Timedelta(minutes=12), df_rain_h.get("rain_chmi"), width=bar_width, label="Skutečné srážky (mm/h)", color="#1f77b4", alpha=0.85)

for _, row in df_pred.iterrows():
    t_pt = row.get("time")
    val_pt = float(row.get("rain_pred"))
    if t_pt > now_local and val_pt >= 0.2:
        ax2.annotate(f"{val_pt:.1f}", xy=(t_pt + pd.Timedelta(minutes=12), val_pt), xytext=(0, 3), textcoords="offset points", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#b35900")

if not df_rain_h.empty:
    for _, row in df_rain_h.iterrows():
        t_pt = row.get("time")
        val_pt = float(row.get("rain_chmi"))
        if val_pt >= 0.2:
            ax2.annotate(f"{val_pt:.1f}", xy=(t_pt - pd.Timedelta(minutes=12), val_pt), xytext=(0, 3), textcoords="offset points", ha="center", va="bottom", fontsize=8.5, fontweight="bold", color="#0d47a1")

rain_max = float(df_pred.get("rain_pred").max())
if not df_rain_h.empty:
    rain_max = max(rain_max, float(df_rain_h.get("rain_chmi").max()))

ax2.axvline(now_local, color="red", linestyle=":", linewidth=1.8)
ax2.set_ylim(0, max(1.5, rain_max * 1.3))
ax2.yaxis.set_visible(False)
ax2.grid(True, axis="x", linestyle="--", alpha=0.5)
ax2.tick_params(axis="x", labelbottom=False)

ax2_snow = ax2.twinx()
ax2_snow.fill_between(df_pred.get("time"), df_pred.get("snow_pred"), color="#00bfff", alpha=0.28, step="mid", label="Předpověď sněžení (cm/h)")
ax2_snow.plot(df_pred.get("time"), df_pred.get("snow_pred"), color="#009acd", linewidth=1.3, drawstyle="steps-mid")

snow_top = max(5.0, float(df_pred.get("snow_pred").max()) * 1.35)
if not df_snow_cm.empty:
    ax2_snow.plot(df_snow_cm.get("time"), df_snow_cm.get("snow_cm"), label="Výška sněhu (cm)", color="#003366", linewidth=2.4)
    snow_top = max(snow_top, float(df_snow_cm.get("snow_cm").max()) * 1.35)
    last_s = df_snow_cm.tail(1).squeeze()
    ax2_snow.annotate(f"{float(last_s.get('snow_cm')):.0f} cm", xy=(last_s.get("time"), float(last_s.get("snow_cm"))), xytext=(6, 4), textcoords="offset points", ha="left", va="bottom", fontsize=10, fontweight="bold", color="#003366", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#003366", alpha=0.9))

ax2_snow.yaxis.set_visible(False)
ax2_snow.set_ylim(0, snow_top)

h1, l1 = ax2.get_legend_handles_labels()
h2, l2 = ax2_snow.get_legend_handles_labels()
ax2.legend(h1 + h2, l1 + l2, loc="upper left")

# 3. panel: Vlhkost + Vítr
ax3.plot(df_pred.get("time"), df_pred.get("hum_pred"), label="Předpověď vlhkosti (%)", color="#2ca02c", linestyle="--", marker="o", markersize=2.5)
hum_min = float(df_pred.get("hum_pred").min())
if not df_hum.empty:
    ax3.plot(df_hum.get("time"), df_hum.get("hum_chmi"), label="Skutečná vlhkost (%)", color="#008080", linewidth=2.2)
    hum_min = min(hum_min, float(df_hum.get("hum_chmi").min()))

for _, row in df_pred.iterrows():
    t_pt = row.get("time")
    val_pt = float(row.get("hum_pred"))
    if t_pt > now_local + pd.Timedelta(hours=2) and t_pt.hour in (0, 6, 12, 18):
        ax3.annotate(f"{val_pt:.0f}%", xy=(t_pt, val_pt), xytext=(0, 6), textcoords="offset points", ha="center", va="bottom", fontsize=9, fontweight="bold", color="#1e7b1e")

if not df_hum.empty:
    last_h = df_hum.tail(1).squeeze()
    t_lh = last_h.get("time")
    v_lh = float(last_h.get("hum_chmi"))
    ax3.annotate(f"{v_lh:.0f}%", xy=(t_lh, v_lh), xytext=(6, 3), textcoords="offset points", ha="left", va="bottom", fontsize=10, fontweight="bold", color="#006666", bbox=dict(boxstyle="round,pad=0.2", fc="white", ec="#008080", alpha=0.9))
    for _, row in df_hum.iterrows():
        t_pt = row.get("time")
        val_pt = float(row.get("hum_chmi"))
        if t_pt.minute == 0 and t_pt.hour in (0, 6, 12, 18) and abs((t_lh - t_pt).total_seconds()) > 7200:
            ax3.annotate(f"{val_pt:.0f}%", xy=(t_pt, val_pt), xytext=(0, 6), textcoords="offset points", ha="center", va="bottom", fontsize=9, fontweight="bold", color="#006666")

ax3.axvline(now_local, color="red", linestyle=":", linewidth=1.8)
ax3.set_ylim(min(60, int(hum_min) - 3), 106)
ax3.yaxis.set_visible(False)
ax3.grid(True, axis="x", linestyle="--", alpha=0.5)
ax3.tick_params(axis="x", labelbottom=False)

ax3_wind = ax3.twinx()
ax3_wind.plot(df_pred.get("time"), df_pred.get("wind_pred"), label="Předpověď větru (m/s)", color="#9467bd", linestyle="--", linewidth=1.6)
wind_max = float(df_pred.get("wind_pred").max())

if not df_wind.empty:
    ax3_wind.plot(df_wind.get("time"), df_wind.get("wind_chmi"), label="Skutečný vítr (m/s)", color="#6a0dad", linewidth=2.2)
    wind_max = max(wind_max, float(df_wind.get("wind_chmi").max()))
    last_w = df_wind.tail(1).squeeze()
    t_lw = last_w.get("time")
    v_lw = float(last_w.get("wind_chmi"))
    arr_lw = ""
    if not df_wdir.empty:
        arr_lw = " " + wind_arrow(float(df_wdir.tail(1).squeeze().get("dir_chmi")))
    ax3_wind.annotate(f"{v_lw:.1f} m/s{arr_lw}", xy=(t_lw, v_lw), xytext=(6, -12), textcoords="offset points", ha="left", va="top", fontsize=10.5, fontweight="bold", color="#4b0082", bbox=dict(boxstyle="round,pad=0.25", fc="white", ec="#6a0dad", alpha=0.9))

for _, row in df_pred.iterrows():
    t_pt = row.get("time")
    val_pt = float(row.get("wind_pred"))
    dir_pt = float(row.get("wdir_pred"))
    if t_pt > now_local + pd.Timedelta(hours=2) and t_pt.hour in (0, 6, 12, 18):
        ax3_wind.annotate(f"{val_pt:.1f} {wind_arrow(dir_pt)}", xy=(t_pt, val_pt), xytext=(0, 6), textcoords="offset points", ha="center", va="bottom", fontsize=9.5, fontweight="bold", color="#5b2c6f")

ax3_wind.yaxis.set_visible(False)
ax3_wind.set_ylim(0, max(8.0, wind_max * 1.5))

h3, l3 = ax3.get_legend_handles_labels()
h4, l4 = ax3_wind.get_legend_handles_labels()
ax3.legend(h3 + h4, l3 + l4, loc="lower left", bbox_to_anchor=(0.0, 1.01), ncol=4, frameon=False, fontsize=9)

ax1.set_xlim(x_start, x_end)

for ax in (ax1, ax2, ax3):
    for t_midnight in pd.date_range(x_start.floor("D"), x_end.ceil("D"), freq="1D"):
        if x_start <= t_midnight <= x_end:
            ax.axvline(t_midnight, color="black", linestyle="-", linewidth=1.0, alpha=0.3)

dny_cz = ("Po", "Út", "St", "Čt", "Pá", "So", "Ne")
for t_day in pd.date_range(x_start.floor("D"), x_end.floor("D"), freq="1D"):
    t_mid = max(x_start, t_day) + (min(x_end, t_day + pd.Timedelta(days=1)) - max(x_start, t_day)) / 2
    if (min(x_end, t_day + pd.Timedelta(days=1)) - max(x_start, t_day)) >= pd.Timedelta(hours=6):
        den_zkratka = get_item(dny_cz, t_day.weekday())
        ax1.text(t_mid, 1.02, f"{den_zkratka} {t_day.strftime('%d. %m.')}", transform=ax1.get_xaxis_transform(), ha="center", va="bottom", fontsize=10, fontweight="bold", color="#333333")

plt.tight_layout()
plt.savefig("kubova_hut_teploty.png", dpi=150)

