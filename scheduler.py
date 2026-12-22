import json
import os
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas

HISTORY_FILE = Path("history.json")
REPLACEMENTS_FILE = Path("replacements.json")

# Ваги у "півбалах" (x2), щоб чесно ділити бал читання (1.0 -> 0.5 + 0.5) без float-похибок
WEIGHTS_X2 = {
    "lettore": 2,
    "incenso": 2,
    "accolito": 4,
    "cantore": 4,
    "pane": 6,
}

DAYS = ["LUN", "MAR", "MER", "GIO", "VEN", "SAB", "DOM"]
DAY_NAMES_IT = {
    "LUN": "LUNEDI",
    "MAR": "MARTEDI",
    "MER": "MERCOLEDI",
    "GIO": "GIOVEDI",
    "VEN": "VENERDI",
    "SAB": "SABATO",
    "DOM": "DOMENICA",
}
PANE_DAYS = {"LUN", "MAR", "GIO", "VEN"}


@dataclass(frozen=True)
class Person:
    name: str
    seminarista: bool
    roles: frozenset
    max_weekly_points: int  # у звичайних балах (конвертується у x2)


PEOPLE = [
    # Семінаристи
    Person("Sebastian", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 18),
    Person("Stefan", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 18),
    Person("Juan Jose", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 18),
    Person("Adam", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 18),
    Person("Mattias", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 18),
    Person("Luciano", True, frozenset({"pane", "accolito", "incenso"}), 18),
    # Пресвітери / кантори та читці
    Person("Alejandro", False, frozenset({"cantore"}), 8),
    Person("Giovanni", False, frozenset({"cantore", "lettore"}), 8),
    Person("Luigi", False, frozenset({"cantore", "lettore"}), 8),
    Person("Alvaro", False, frozenset({"cantore"}), 8),
    Person("Landorff", False, frozenset({"cantore"}), 8),
    Person("Thiago", False, frozenset({"cantore"}), 8),
    Person("Eliasz", False, frozenset({"cantore"}), 8),
    Person("Tomasz", False, frozenset({"cantore"}), 8),
    Person("Pierre", False, frozenset({"lettore"}), 8),
    Person("Jose Antonio", False, frozenset({"lettore"}), 8),
    Person("Jose Eugenio", False, frozenset({"lettore"}), 8),
    Person("Mwansa", False, frozenset({"lettore"}), 8),
]

PEOPLE_BY_NAME = {p.name: p for p in PEOPLE}
PANE_POOL = [p for p in PEOPLE if p.seminarista and "pane" in p.roles]

SEMINARISTA_READERS = ("Sebastian", "Stefan", "Juan Jose", "Adam", "Mattias")

LETTORE_CYCLE = [
    ("Jose Eugenio",),
    ("Jose Antonio",),
    ("Mwansa", "Giovanni"),
    ("Pierre",),
    ("Luigi",),
    ("SEMINARISTA_GROUP",),
]


def load_history() -> dict:
    if HISTORY_FILE.exists():
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    else:
        data = {}
    data.setdefault("points_x2", {})
    data.setdefault("last_role", {})
    data.setdefault("last_day_index", {})
    data.setdefault("streak", {})
    data.setdefault("pane_cursor", 0)
    data.setdefault("lettore_cursor", 0)

    legacy_points = data.get("points", {})
    for p in PEOPLE:
        if p.name not in data["points_x2"]:
            data["points_x2"][p.name] = int(legacy_points.get(p.name, 0)) * 2
        data["last_role"].setdefault(p.name, None)
        data["last_day_index"].setdefault(p.name, -99)
        data["streak"].setdefault(p.name, 0)
    return data


def load_overrides() -> tuple[list[dict], bool]:
    if not REPLACEMENTS_FILE.exists():
        return [], False
    raw = json.loads(REPLACEMENTS_FILE.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return raw, True
    if isinstance(raw, dict):
        return raw.get("overrides", []), False
    return [], False


def save_overrides(items: list[dict], was_list: bool) -> None:
    payload = items if was_list else {"overrides": items}
    REPLACEMENTS_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def normalize_role(role: str) -> str:
    r = (role or "").strip().lower()
    aliases = {
        "lodi": "cantore_lodi",
        "cantore_lodi": "cantore_lodi",
        "eucaristia": "cantore_euc_vesp",
        "eucaristia-vespri": "cantore_euc_vesp",
        "cantore_euc_vesp": "cantore_euc_vesp",
        "ii_vespri": "cantore_ii_vespri",
        "vespri": "cantore_ii_vespri",
        "accolito_1": "accolito",
        "accolito_2": "accolito",
    }
    return aliases.get(r, r)


def apply_replacements(history: dict, week_dates: dict[str, str]) -> tuple[list[str], dict[str, set[str]], set[str]]:
    notes: list[str] = []
    cancelled_roles_by_date: dict[str, set[str]] = {}
    cancelled_days: set[str] = set()

    items, was_list = load_overrides()
    changed = False

    for item in items:
        date_str = item.get("date", "")
        otype = item.get("type", "replace")

        if otype == "cancel_day":
            if date_str:
                cancelled_days.add(date_str)
            if date_str in week_dates.values():
                reason = item.get("reason") or "Uscita / Pellegrinaggio"
                notes.append(f"{date_str}: giorno annullato ({reason})")
            continue

        if otype == "cancel_role":
            role_raw = item.get("role", "")
            role_norm = normalize_role(role_raw)
            if date_str:
                cancelled_roles_by_date.setdefault(date_str, set()).add(role_norm)
            if date_str in week_dates.values():
                reason = item.get("reason") or "Uscita"
                notes.append(f"{date_str} {role_raw}: annullato ({reason})")
            continue

        if item.get("applied"):
            continue
        role_raw = item.get("role", "lettore")
        base_role = role_raw.split("_")[0].lower()
        w_x2 = WEIGHTS_X2.get(base_role, 2)
        src = item.get("from")
        dst = item.get("to")
        if src and dst:
            history["points_x2"][src] = max(0, history["points_x2"].get(src, 0) - w_x2)
            history["points_x2"][dst] = history["points_x2"].get(dst, 0) + w_x2
            item["applied"] = True
            changed = True
            notes.append(f"{date_str} {role_raw}: {src} -> {dst} (-{w_x2/2:g}/+{w_x2/2:g})")

    if changed:
        save_overrides(items, was_list)

    return notes, cancelled_roles_by_date, cancelled_days


def next_monday_from_now(now: datetime) -> datetime:
    days_ahead = (7 - now.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (now + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)


def pick_person(
    slot_name: str,
    role: str,
    day_idx: int,
    used_today: set[str],
    weekly_points_x2: dict[str, int],
    weekly_roles: dict[str, list[str]],
    history: dict,
    seminarista_only: bool,
) -> Person:
    def allowed_for_slot(p: Person) -> bool:
        if role not in p.roles:
            return False
        if seminarista_only and not p.seminarista:
            return False
        # Alejandro — тільки на LODI або на недільні II Vespri
        if p.name == "Alejandro" and slot_name not in {"CANTORE_LODI", "CANTORE_II_VESPRI"}:
            return False
        return True

    # Строго 1 служіння на день (якщо можливо)
    candidates = [p for p in PEOPLE if allowed_for_slot(p) and p.name not in used_today]
    if not candidates:
        candidates = [p for p in PEOPLE if allowed_for_slot(p)]
    if not candidates:
        candidates = [p for p in PEOPLE if role in p.roles]

    def score(p: Person) -> tuple:
        cap_x2 = p.max_weekly_points * 2
        over_cap = 1 if weekly_points_x2[p.name] + WEIGHTS_X2[role] > cap_x2 else 0

        # Головна вимога: кожен день інше служіння (не повторювати останню роль і не накопичувати ту саму роль за тиждень)
        prev_role_same = 1 if history["last_role"].get(p.name) == role else 0
        same_role_count_week = weekly_roles.get(p.name, []).count(role)

        special_penalty = 0
        if p.name == "Giovanni" and slot_name == "CANTORE_II_VESPRI":
            special_penalty = 5

        # Більше співу семінаристам (дозволяємо їм служити кілька днів поспіль без штрафу за streak)
        hist_pts_x2 = history["points_x2"].get(p.name, 0)
        if role == "cantore":
            sem_bias = -14 if p.seminarista else 0
            score_pts = max(0, hist_pts_x2 + sem_bias)
        else:
            score_pts = hist_pts_x2

        return (
            over_cap,
            special_penalty,
            prev_role_same,
            same_role_count_week,
            score_pts,
            weekly_points_x2[p.name],
            p.name,
        )

    candidates.sort(key=score)
    return candidates[0]


def pick_lettore_group(
    day_idx: int,
    used_today: set[str],
    weekly_points_x2: dict[str, int],
    weekly_roles: dict[str, list[str]],
    history: dict,
    seminarista_lettore_used_week: bool,
) -> tuple[list[str], int, bool]:
    cursor = int(history.get("lettore_cursor", 0)) % len(LETTORE_CYCLE)
    n = len(LETTORE_CYCLE)

    for offset in range(n):
        idx = (cursor + offset) % n
        group = LETTORE_CYCLE[idx]

        if group == ("SEMINARISTA_GROUP",):
            if seminarista_lettore_used_week:
                continue
            candidates = [
                PEOPLE_BY_NAME[name]
                for name in SEMINARISTA_READERS
                if name in PEOPLE_BY_NAME
                and name not in used_today
                and weekly_points_x2[name] + WEIGHTS_X2["lettore"] <= PEOPLE_BY_NAME[name].max_weekly_points * 2
            ]
            if candidates:
                candidates.sort(
                    key=lambda p: (
                        1 if history["last_role"].get(p.name) == "lettore" else 0,
                        weekly_roles.get(p.name, []).count("lettore"),
                        history["points_x2"].get(p.name, 0),
                        p.name,
                    )
                )
                chosen = candidates[0]
                history["lettore_cursor"] = (idx + 1) % n
                return [chosen.name], WEIGHTS_X2["lettore"], True
            continue

        if group == ("Mwansa", "Giovanni"):
            if "Mwansa" not in used_today and "Giovanni" not in used_today:
                history["lettore_cursor"] = (idx + 1) % n
                return ["Mwansa", "Giovanni"], 1, seminarista_lettore_used_week
            continue

        person_name = group[0]
        person = PEOPLE_BY_NAME.get(person_name)
        if not person or person_name in used_today:
            continue
        if weekly_points_x2[person_name] + WEIGHTS_X2["lettore"] <= person.max_weekly_points * 2:
            history["lettore_cursor"] = (idx + 1) % n
            return [person_name], WEIGHTS_X2["lettore"], seminarista_lettore_used_week

    p = pick_person("LETTORE", "lettore", day_idx, used_today, weekly_points_x2, weekly_roles, history, False)
    used_sem = seminarista_lettore_used_week or p.seminarista
    return [p.name], WEIGHTS_X2["lettore"], used_sem


def record_assignment(
    history: dict,
    weekly_points_x2: dict[str, int],
    weekly_roles: dict[str, list[str]],
    person_name: str,
    role: str,
    day_idx: int,
    points_x2: int | None = None,
) -> None:
    pts = WEIGHTS_X2[role] if points_x2 is None else points_x2
    weekly_points_x2[person_name] += pts
    weekly_roles.setdefault(person_name, []).append(role)
    history["points_x2"][person_name] = history["points_x2"].get(person_name, 0) + pts
    if history["last_day_index"].get(person_name) == day_idx - 1:
        history["streak"][person_name] = history["streak"].get(person_name, 1) + 1
    else:
        history["streak"][person_name] = 1
    history["last_role"][person_name] = role
    history["last_day_index"][person_name] = day_idx


def is_role_cancelled(role_keys: set[str], cancelled_set: set[str]) -> bool:
    return bool(role_keys & cancelled_set)


def generate_pdf(
    pdf_path: Path,
    date_range: str,
    week_dates: dict[str, str],
    schedule: dict[str, dict],
    cancelled_days: set[str],
    notes: list[str],
) -> None:
    c = canvas.Canvas(str(pdf_path), pagesize=A4)
    width, height = A4

    # --- Сторінка 1: SERVIZIO CANTORI ---
    margin = 14 * mm
    y = height - margin

    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin, y, "DOMUS BETHANIAE")
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(width - margin, y, date_range)
    y -= 6 * mm
    c.setFont("Helvetica-Bold", 13)
    c.drawString(margin, y, "SERVIZIO CANTORI")
    y -= 8 * mm

    col_widths = [32 * mm, 44 * mm, 76 * mm, 30 * mm]
    headers = ["GIORNO", "LODI", "EUCARISTIA / VESPRI", "PANE"]

    def draw_row(row_vals: list[str], row_h: float, is_header: bool = False) -> None:
        nonlocal y
        x = margin
        if is_header:
            c.setFillColor(colors.HexColor("#E8ECEF"))
            c.rect(margin, y - row_h, sum(col_widths), row_h, fill=1, stroke=1)
            c.setFillColor(colors.black)
            c.setFont("Helvetica-Bold", 9)
        else:
            c.setFont("Helvetica", 9)

        for idx, val in enumerate(row_vals):
            w = col_widths[idx]
            if not is_header:
                c.rect(x, y - row_h, w, row_h, fill=0, stroke=1)
            lines = val.split("\n")
            text_y = y - 4.5 * mm
            for line in lines[:3]:
                c.drawString(x + 2 * mm, text_y, line[:48])
                text_y -= 4.2 * mm
            x += w
        y -= row_h

    draw_row(headers, 8 * mm, is_header=True)

    pane_summary_parts = []
    for d in DAYS:
        d_date = week_dates[d]
        day_label = f"{DAY_NAMES_IT[d]}\n{d_date[5:]}"
        if d_date in cancelled_days:
            draw_row([day_label, "ANNULLATO", "Uscita / Pellegrinaggio", "—"], 13 * mm)
            continue

        s = schedule[d]
        if d == "DOM":
            lodi_txt = ""
        else:
            lodi_txt = s.get("CANTORE_LODI", "—")

        if d == "MER":
            euc_txt = "Celebrazione di Parola\n* Provvede il gruppo di preparazione *"
        elif d == "DOM":
            euc_txt = f"II Vespri: {s.get('CANTORE_II_VESPRI', '—')}"
        elif d == "SAB":
            euc_txt = "Provvede il gruppo di preparazione"
        else:
            c1 = s.get("CANTORE_EUC_VESP_1", "—")
            c2 = s.get("CANTORE_EUC_VESP_2", "—")
            euc_txt = f"{c1}, {c2}".strip(", ")

        pane_txt = s.get("PANE", "—")
        if d in PANE_DAYS and pane_txt != "—":
            pane_summary_parts.append(f"{d}-{pane_txt.upper()}")

        draw_row([day_label, lodi_txt, euc_txt, pane_txt], 13 * mm)

    y -= 6 * mm
    c.setFont("Helvetica-Bold", 9.5)
    c.drawString(margin, y, "PANE (LUN, MAR, GIO, VEN): " + (", ".join(pane_summary_parts) if pane_summary_parts else "—"))
    y -= 6 * mm
    c.setFont("Helvetica-Oblique", 8.5)
    c.drawString(margin, y, "* Provvede il gruppo di preparazione *")

    if notes:
        y -= 8 * mm
        c.setFont("Helvetica-Bold", 9)
        c.drawString(margin, y, "Note / Variazioni:")
        y -= 4.5 * mm
        c.setFont("Helvetica", 8.5)
        for n in notes[:6]:
            c.drawString(margin, y, f"- {n}")
            y -= 4.2 * mm

    c.showPage()

    # --- Сторінка 2: SERVIZIO LITURGICO (без колонки LODI + EUCARISTIA) ---
    y = height - margin
    c.setFont("Helvetica-Bold", 16)
    c.drawString(margin, y, "DOMUS BETHANIAE")
    c.setFont("Helvetica-Bold", 12)
    c.drawRightString(width - margin, y, date_range)
    y -= 6 * mm
    c.setFont("Helvetica-Bold", 13)
    c.drawString(margin, y, "SERVIZIO LITURGICO")
    y -= 8 * mm

    lit_widths = [34 * mm, 54 * mm, 62 * mm, 32 * mm]
    lit_headers = ["GIORNO", "LETTORE", "ACCOLITO 1 / 2", "INCENSO"]

    x = margin
    c.setFillColor(colors.HexColor("#E8ECEF"))
    c.rect(margin, y - 8 * mm, sum(lit_widths), 8 * mm, fill=1, stroke=1)
    c.setFillColor(colors.black)
    c.setFont("Helvetica-Bold", 8.5)
    for idx, h_txt in enumerate(lit_headers):
        c.drawString(x + 2 * mm, y - 5 * mm, h_txt)
        x += lit_widths[idx]
    y -= 8 * mm

    for d in DAYS:
        d_date = week_dates[d]
        row_h = 14 * mm
        day_label = f"{DAY_NAMES_IT[d]}\n{d_date[5:]}"

        if d_date in cancelled_days:
            vals = [day_label, "ANNULLATO", "—", "—"]
        else:
            s = schedule[d]
            if d == "DOM":
                lett = "—"
                acc = f"1: {s.get('ACCOLITO_1', '—')}\n2: {s.get('ACCOLITO_2', '—')}"
                inc = s.get("INCENSO", "—")
            else:
                lett = s.get("LETTORE", "—")
                acc = s.get("ACCOLITO", "—")
                inc = "—"
            vals = [day_label, lett, acc, inc]

        x = margin
        c.setFont("Helvetica", 8.5)
        for idx, val in enumerate(vals):
            w = lit_widths[idx]
            c.rect(x, y - row_h, w, row_h, fill=0, stroke=1)
            ty = y - 4.5 * mm
            for line in val.split("\n")[:3]:
                c.drawString(x + 2 * mm, ty, line[:42])
                ty -= 4.2 * mm
            x += w
        y -= row_h

    y -= 8 * mm
    c.setFont("Helvetica", 9)
    c.drawString(margin, y, f"DOMUS BETHANIAE  |  {date_range}")

    c.save()


def send_telegram_document(pdf_path: Path, caption: str) -> None:
    token = (os.environ.get("TELEGRAM_BOT_TOKEN") or "").strip()
    chat_id = (os.environ.get("TELEGRAM_CHAT_ID") or "").strip()
    if not token or not chat_id:
        print("Telegram змінні не задані — пропускаю надсилання.")
        return

    boundary = "----DomusBethaniaeBoundary7MA4YWxkTrZu0gW"
    url = f"https://api.telegram.org/bot{token}/sendDocument"

    body = bytearray()

    def add_field(name: str, value: str) -> None:
        body.extend(f"--{boundary}\r\n".encode())
        body.extend(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode())
        body.extend(value.encode("utf-8"))
        body.extend(b"\r\n")

    add_field("chat_id", chat_id)
    add_field("caption", caption)

    pdf_bytes = pdf_path.read_bytes()
    body.extend(f"--{boundary}\r\n".encode())
    body.extend(
        f'Content-Disposition: form-data; name="document"; filename="{pdf_path.name}"\r\n'.encode()
    )
    body.extend(b"Content-Type: application/pdf\r\n\r\n")
    body.extend(pdf_bytes)
    body.extend(f"\r\n--{boundary}--\r\n".encode())

    req = urllib.request.Request(
        url,
        data=bytes(body),
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        resp.read()


def main() -> None:
    history = load_history()

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    monday = next_monday_from_now(now)
    sunday = monday + timedelta(days=6)
    date_range = f"{monday.strftime('%d %b').upper()} - {sunday.strftime('%d %b').upper()}"

    week_dates = {
        d: (monday + timedelta(days=i)).strftime("%Y-%m-%d")
        for i, d in enumerate(DAYS)
    }

    applied_notes, cancelled_roles_by_date, cancelled_days = apply_replacements(history, week_dates)

    schedule: dict[str, dict] = {d: {} for d in DAYS}
    used_today: dict[str, set[str]] = {d: set() for d in DAYS}
    weekly_points_x2: dict[str, int] = {p.name: 0 for p in PEOPLE}
    weekly_roles: dict[str, list[str]] = {p.name: [] for p in PEOPLE}
    seminarista_lettore_used_week = False

    # 1. Якірне служіння PANE — строго по колу лише на LUN, MAR, GIO, VEN
    pane_cursor = int(history.get("pane_cursor", 0)) % max(1, len(PANE_POOL))
    for day_idx, d in enumerate(DAYS):
        d_date = week_dates[d]
        if d_date in cancelled_days or d not in PANE_DAYS:
            continue
        canc_roles = cancelled_roles_by_date.get(d_date, set())
        if is_role_cancelled({"pane"}, canc_roles):
            continue

        person = PANE_POOL[pane_cursor % len(PANE_POOL)]
        pane_cursor = (pane_cursor + 1) % len(PANE_POOL)

        schedule[d]["PANE"] = person.name
        used_today[d].add(person.name)
        record_assignment(history, weekly_points_x2, weekly_roles, person.name, "pane", day_idx)

    history["pane_cursor"] = pane_cursor

    # 2. Решта ролей
    for day_idx, d in enumerate(DAYS):
        d_date = week_dates[d]
        if d_date in cancelled_days:
            continue
        canc_roles = cancelled_roles_by_date.get(d_date, set())

        if d != "DOM":
            if not is_role_cancelled({"cantore_lodi", "cantore"}, canc_roles):
                p = pick_person(
                    "CANTORE_LODI", "cantore", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, False
                )
                schedule[d]["CANTORE_LODI"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, weekly_roles, p.name, "cantore", day_idx)

            if d not in {"MER", "SAB"} and not is_role_cancelled({"cantore_euc_vesp"}, canc_roles):
                for slot_name in ("CANTORE_EUC_VESP_1", "CANTORE_EUC_VESP_2"):
                    p = pick_person(
                        slot_name, "cantore", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, False
                    )
                    schedule[d][slot_name] = p.name
                    used_today[d].add(p.name)
                    record_assignment(history, weekly_points_x2, p.name, "cantore", day_idx)

            if not is_role_cancelled({"accolito"}, canc_roles):
                p = pick_person(
                    "ACCOLITO", "accolito", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                )
                schedule[d]["ACCOLITO"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, p.name, "accolito", day_idx)

            if not is_role_cancelled({"lettore"}, canc_roles):
                readers, pts_each_x2, seminarista_lettore_used_week = pick_lettore_group(
                    day_idx,
                    used_today[d],
                    weekly_points_x2,
                    weekly_roles,
                    history,
                    seminarista_lettore_used_week,
                )
                schedule[d]["LETTORE"] = ", ".join(readers)
                for r_name in readers:
                    used_today[d].add(r_name)
                    record_assignment(
                        history, weekly_points_x2, weekly_roles, r_name, "lettore", day_idx, points_x2=pts_each_x2
                    )
        else:
            if not is_role_cancelled({"cantore_ii_vespri", "cantore"}, canc_roles):
                p = pick_person(
                    "CANTORE_II_VESPRI", "cantore", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, False
                )
                schedule[d]["CANTORE_II_VESPRI"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, p.name, "cantore", day_idx)

            for slot_name in ("ACCOLITO_1", "ACCOLITO_2"):
                if not is_role_cancelled({"accolito"}, canc_roles):
                    p = pick_person(
                        slot_name, "accolito", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                    )
                    schedule[d][slot_name] = p.name
                    used_today[d].add(p.name)
                    record_assignment(history, weekly_points_x2, p.name, "accolito", day_idx)

            if not is_role_cancelled({"incenso"}, canc_roles):
                p = pick_person(
                    "INCENSO", "incenso", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                )
                schedule[d]["INCENSO"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, p.name, "incenso", day_idx)

    for p in PEOPLE:
        if history["last_day_index"].get(p.name, -99) >= 0:
            history["last_day_index"][p.name] -= 7

    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    pdf_path = Path(f"Foglio_CANTO-LITURGIA_{monday.strftime('%Y-%m-%d')}.pdf")
    generate_pdf(pdf_path, date_range, week_dates, schedule, cancelled_days, applied_notes)

    caption = f"DOMUS BETHANIAE ({date_range})"
    if applied_notes:
        caption += "\n" + "\n".join(f"- {n}" for n in applied_notes[:4])

    send_telegram_document(pdf_path, caption)
    print(f"Згенеровано та надіслано: {pdf_path}")


if __name__ == "__main__":
    main()
