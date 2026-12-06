import os
import time
import threading
from datetime import date, timedelta
from http.server import HTTPServer, BaseHTTPRequestHandler

import pandas as pd
import requests
from garminconnect import Garmin

GARMIN_EMAIL = os.getenv("GARMIN_EMAIL", "")
GARMIN_PASSWORD = os.getenv("GARMIN_PASSWORD", "")
TG_BOT_TOKEN = os.getenv("TG_BOT_TOKEN", "")
TG_CHAT_ID = str(os.getenv("TG_CHAT_ID", "")).strip()

TG_API_URL = f"https://api.telegram.org/bot{TG_BOT_TOKEN}"


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"Garmin Telegram Bot is running")

    def log_message(self, format, *args):
        return


def start_health_server():
    port = os.getenv("PORT")
    if port:
        server = HTTPServer(("0.0.0.0", int(port)), HealthHandler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()


def send_telegram(chat_id: str, text: str):
    url = f"{TG_API_URL}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
    }
    requests.post(url, json=payload, timeout=15)


def get_garmin_client() -> Garmin:
    client = Garmin(GARMIN_EMAIL, GARMIN_PASSWORD)
    client.login()
    return client


def format_duration(seconds: float) -> str:
    if not seconds:
        return "0 мин"
    total_sec = int(seconds)
    hours = total_sec // 3600
    minutes = (total_sec % 3600) // 60
    secs = total_sec % 60
    if hours > 0:
        return f"{hours} ч {minutes:02d} мин"
    return f"{minutes} мин {secs:02d} сек"


def format_pace(speed_mps: float, sport_key: str) -> str:
    if not speed_mps or speed_mps <= 0:
        return "—"
    if "cycling" in sport_key:
        kmh = speed_mps * 3.6
        return f"{kmh:.1f} км/ч"
    if "swimming" in sport_key:
        sec_per_100m = 100.0 / speed_mps
        mins = int(sec_per_100m // 60)
        secs = int(sec_per_100m % 60)
        return f"{mins}:{secs:02d} /100м"
    sec_per_km = 1000.0 / speed_mps
    mins = int(sec_per_km // 60)
    secs = int(sec_per_km % 60)
    return f"{mins}:{secs:02d} /км"


def build_today_report(client: Garmin) -> str:
    activities = client.get_activities(0, 1)
    if not activities:
        return "Тренировок в Garmin Connect пока не найдено."

    act = activities[0]
    name = act.get("activityName", "Тренировка")
    start_time = act.get("startTimeLocal", "")[:16]
    sport_key = act.get("activityType", {}).get("typeKey", "").lower()

    dist_m = act.get("distance") or 0
    dist_km = dist_m / 1000.0
    duration_s = act.get("duration") or 0
    avg_speed = act.get("averageSpeed") or 0
    avg_hr = act.get("averageHR")
    max_hr = act.get("maxHR")
    te_aero = act.get("aerobicTrainingEffect")
    te_anaero = act.get("anaerobicTrainingEffect")
    load = act.get("activityTrainingLoad")
    cadence = act.get("averageRunningCadenceInStepsPerMinute") or act.get("averageBikingCadenceInRevPerMinute")
    stride = act.get("avgStrideLength")

    lines = [
        f"<b>{name}</b> ({start_time})",
        f"• Дистанция: <b>{dist_km:.2f} км</b>" if dist_km > 0 else "• Дистанция: —",
        f"• Время: <b>{format_duration(duration_s)}</b>",
        f"• Темп / скорость: <b>{format_pace(avg_speed, sport_key)}</b>",
    ]
    if avg_hr:
        hr_str = f"{int(avg_hr)} уд/мин" + (f" (макс. {int(max_hr)})" if max_hr else "")
        lines.append(f"• Пульс: <b>{hr_str}</b>")
    if load or te_aero is not None:
        te_parts = []
        if te_aero is not None:
            te_parts.append(f"аэроб. {te_aero:.1f}")
        if te_anaero is not None:
            te_parts.append(f"анаэроб. {te_anaero:.1f}")
        if load:
            te_parts.append(f"нагрузка {int(load)}")
        lines.append(f"• Эффект: <b>{', '.join(te_parts)}</b>")
    if cadence:
        unit = "ш/м" if "running" in sport_key else "об/мин"
        bio = f"каденс {int(cadence)} {unit}"
        if stride and "running" in sport_key:
            bio += f", шаг {stride / 100.0:.2f} м"
        lines.append(f"• Биомеханика: <b>{bio}</b>")

    return "\n".join(lines)


def build_week_report(client: Garmin) -> str:
    today = date.today()
    week_ago = today - timedelta(days=6)
    activities = client.get_activities_by_date(week_ago.isoformat(), today.isoformat())

    lines = [f"<b>Сводка за 7 дней ({week_ago.strftime('%d.%m')} – {today.strftime('%d.%m')}):</b>"]

    if activities:
        records = []
        for a in activities:
            t_key = a.get("activityType", {}).get("typeKey", "").lower()
            if "running" in t_key:
                sport = "Бег"
            elif "cycling" in t_key:
                sport = "Вело"
            elif "swimming" in t_key:
                sport = "Плавание"
            else:
                sport = "Другое"
            records.append({
                "sport": sport,
                "dist_km": (a.get("distance") or 0) / 1000.0,
                "dur_sec": a.get("duration") or 0,
                "load": a.get("activityTrainingLoad") or 0,
            })

        df = pd.DataFrame(records)
        grouped = df.groupby("sport", as_index=False).sum()
        for _, row in grouped.iterrows():
            lines.append(
                f"• {row['sport']}: <b>{row['dist_km']:.1f} км</b> ({format_duration(row['dur_sec'])})"
            )
        total_dur = df["dur_sec"].sum()
        total_load = df["load"].sum()
        lines.append(f"• Общий объём: <b>{format_duration(total_dur)}</b> | Нагрузка: <b>{int(total_load)}</b>")
    else:
        lines.append("• Тренировок за последние 7 дней не найдено.")

    try:
        stats = client.get_stats(today.isoformat())
        rhr = stats.get("restingHeartRate")
        if rhr:
            lines.append(f"• Пульс покоя (RHR): <b>{int(rhr)} уд/мин</b>")
    except Exception:
        pass

    try:
        hrv_data = client.get_hrv_data(today.isoformat())
        hrv_summary = (hrv_data or {}).get("hrvSummary", {})
        last_night = hrv_summary.get("lastNightAvg")
        status = hrv_summary.get("status")
        if last_night:
            status_txt = f" ({status})" if status else ""
            lines.append(f"• HRV за ночь: <b>{int(last_night)} мс{status_txt}</b>")
    except Exception:
        pass

    return "\n".join(lines)


def main():
    if not all([GARMIN_EMAIL, GARMIN_PASSWORD, TG_BOT_TOKEN]):
        raise RuntimeError("Не заданы переменные окружения GARMIN_EMAIL, GARMIN_PASSWORD или TG_BOT_TOKEN.")

    start_health_server()
    garmin = get_garmin_client()
    offset = 0

    while True:
        try:
            resp = requests.get(
                f"{TG_API_URL}/getUpdates",
                params={"timeout": 30, "offset": offset},
                timeout=40,
            ).json()

            for update in resp.get("result", []):
                offset = update["update_id"] + 1
                msg = update.get("message") or {}
                chat_id = str(msg.get("chat", {}).get("id", ""))
                text = (msg.get("text") or "").strip()

                if not chat_id or not text:
                    continue
                if TG_CHAT_ID and chat_id != TG_CHAT_ID:
                    continue

                if text.startswith("/start") or text.startswith("/help"):
                    send_telegram(
                        chat_id,
                        "Бот Garmin на связи.\nДоступные команды:\n/today — последняя тренировка\n/week — сводка за 7 дней",
                    )
                elif text.startswith("/today"):
                    try:
                        report = build_today_report(garmin)
                    except Exception:
                        garmin = get_garmin_client()
                        report = build_today_report(garmin)
                    send_telegram(chat_id, report)
                elif text.startswith("/week"):
                    try:
                        report = build_week_report(garmin)
                    except Exception:
                        garmin = get_garmin_client()
                        report = build_week_report(garmin)
                    send_telegram(chat_id, report)

        except Exception as err:
            print(f"Ошибка цикла опроса: {err}")
            time.sleep(5)


if __name__ == "__main__":
    main()
