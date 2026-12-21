import json
import os
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

HISTORY_FILE = Path("history.json")
REPLACEMENTS_FILE = Path("replacements.json")

WEIGHTS = {
    "lettore": 1,
    "incenso": 1,
    "accolito": 2,
    "cantore": 2,
    "pane": 3,
}

DAYS = ["LUN", "MAR", "MER", "GIO", "VEN", "SAB", "DOM"]


@dataclass(frozen=True)
class Person:
    name: str
    seminarista: bool
    roles: frozenset
    max_weekly_points: int


PEOPLE = [
    # Семінаристи (вищий ліміт балів; закривають Pane, Accolito, Incenso + резерв)
    Person("Sebastian", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 12),
    Person("Stefan", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 12),
    Person("Juan Jose", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 12),
    Person("Adam", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 12),
    Person("Mattias", True, frozenset({"pane", "cantore", "lettore", "accolito", "incenso"}), 12),
    Person("Luciano", True, frozenset({"pane", "accolito", "incenso"}), 12),
    # Кантори та читці
    Person("Alejandro", False, frozenset({"cantore"}), 6),
    Person("Giovanni", False, frozenset({"cantore", "lettore"}), 6),
    Person("Luigi", False, frozenset({"cantore", "lettore"}), 6),
    Person("Alvaro", False, frozenset({"cantore"}), 6),
    Person("Landorff", False, frozenset({"cantore"}), 6),
    Person("Thiago", False, frozenset({"cantore"}), 6),
    Person("Eliasz", False, frozenset({"cantore"}), 6),
    Person("Tomasz", False, frozenset({"cantore"}), 6),
    Person("Pierre", False, frozenset({"lettore"}), 6),
    Person("Jose Antonio", False, frozenset({"lettore"}), 6),
    Person("Jose Eugenio", False, frozenset({"lettore"}), 6),
    Person("Mwansa", False, frozenset({"lettore"}), 6),
]


def load_history() -> dict:
    if HISTORY_FILE.exists():
        data = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    else:
        data = {}
    data.setdefault("points", {})
    data.setdefault("last_role", {})
    data.setdefault("last_day_index", {})
    data.setdefault("streak", {})
    for p in PEOPLE:
        data["points"].setdefault(p.name, 0)
        data["last_role"].setdefault(p.name, None)
        data["last_day_index"].setdefault(p.name, -99)
        data["streak"].setdefault(p.name, 0)
    return data


def apply_replacements(history: dict) -> list[str]:
    """Знімає бали з того, хто мав служити, і додає тому, хто реально відслужив."""
    applied_notes = []
    if not REPLACEMENTS_FILE.exists():
        return applied_notes

    items = json.loads(REPLACEMENTS_FILE.read_text(encoding="utf-8"))
    changed = False
    for item in items:
        if item.get("applied"):
            continue
        role = item.get("role", "lettore")
        w = WEIGHTS.get(role, 1)
        src = item["from"]
        dst = item["to"]

        history["points"][src] = max(0, history["points"].get(src, 0) - w)
        history["points"][dst] = history["points"].get(dst, 0) + w
        item["applied"] = True
        changed = True
        applied_notes.append(f"{item.get('date', '')} {role}: {src} → {dst} (-{w}/+{w})")

    if changed:
        REPLACEMENTS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    return applied_notes


def next_monday_from_now(now: datetime) -> datetime:
    # Наступний понеділок після суботи 15:00
    days_ahead = (7 - now.weekday()) % 7
    if days_ahead == 0:
        days_ahead = 7
    return (now + timedelta(days=days_ahead)).replace(hour=0, minute=0, second=0, microsecond=0)


def build_slots() -> list[tuple[str, str, str, bool]]:
    """Повертає (день, слот, роль, лише_семінаристи)."""
    slots = []
    for d in DAYS[:6]:  # LUN..SAB
        slots.append((d, "CANTORE_LODI", "cantore", False))
        if d != "MER":
            slots.append((d, "CANTORE_EUC_VESP", "cantore", False))
        slots.append((d, "ACCOLITO", "accolito", True))
        slots.append((d, "LETTORE", "lettore", False))

    # PANE — 4 рази на тиждень (лише семінаристи)
    for d in DAYS[:4]:
        slots.append((d, "PANE", "pane", True))

    # DOM (лише семінаристи на Accolito/Incenso; Cantore II Vespri — доступний і Alejandro)
    slots.append(("DOM", "CANTORE_II_VESPRI", "cantore", False))
    slots.append(("DOM", "ACCOLITO_1", "accolito", True))
    slots.append(("DOM", "ACCOLITO_2", "accolito", True))
    slots.append(("DOM", "INCENSO", "incenso", True))
    return slots


def pick_person(
    slot_name: str,
    role: str,
    day_idx: int,
    used_today: set[str],
    weekly_points: dict[str, int],
    history: dict,
    seminarista_only: bool,
) -> Person:
    candidates = [
        p for p in PEOPLE
        if role in p.roles
        and p.name not in used_today
        and (not seminarista_only or p.seminarista)
    ]

    def score(p: Person) -> tuple:
        over_cap = 1 if weekly_points[p.name] + WEIGHTS[role] > p.max_weekly_points else 0
        same_role_prev = (
            1
            if history["last_role"].get(p.name) == role
            and history["last_day_index"].get(p.name) == day_idx - 1
            else 0
        )
        consecutive = history["last_day_index"].get(p.name, -99) == day_idx - 1
        consec_penalty = 0
        if consecutive:
            if not p.seminarista:
                consec_penalty = 2
            elif history["streak"].get(p.name, 0) >= 2:
                consec_penalty = 1

        # Захист від небажаних комбінацій
        special_penalty = 0
        if p.name == "Giovanni" and slot_name == "CANTORE_II_VESPRI":
            special_penalty = 5
        if p.name == "Alejandro" and slot_name not in {"CANTORE_LODI", "CANTORE_II_VESPRI"}:
            special_penalty = 5

        return (
            over_cap,
            special_penalty,
            same_role_prev,
            consec_penalty,
            history["points"].get(p.name, 0),
            weekly_points[p.name],
            p.name,
        )

    candidates.sort(key=score)
    return candidates[0]


def send_telegram(text: str) -> None:
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        print("Telegram змінні не задані — пропускаю надсилання.")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload = json.dumps({"chat_id": chat_id, "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=payload, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        resp.read()


def main() -> None:
    history = load_history()
    applied_notes = apply_replacements(history)

    now = datetime.utcnow()
    monday = next_monday_from_now(now)
    sunday = monday + timedelta(days=6)
    date_range = f"{monday.strftime('%d %b').upper()} - {sunday.strftime('%d %b').upper()}"

    slots = build_slots()
    schedule = {d: {} for d in DAYS}
    used_today = {d: set() for d in DAYS}
    weekly_points = {p.name: 0 for p in PEOPLE}

    for day, slot_name, role, sem_only in slots:
        day_idx = DAYS.index(day)
        person = pick_person(slot_name, role, day_idx, used_today[day], weekly_points, history, sem_only)

        schedule[day][slot_name] = person.name
        used_today[day].add(person.name)
        weekly_points[person.name] += WEIGHTS[role]

        if history["last_day_index"].get(person.name) == day_idx - 1:
            history["streak"][person.name] = history["streak"].get(person.name, 1) + 1
        else:
            history["streak"][person.name] = 1
        history["last_role"][person.name] = role
        history["last_day_index"][person.name] = day_idx

    # Переводимо лічильник днів на кінець тижня для наступного запуску
    for p in PEOPLE:
        if history["last_day_index"].get(p.name, -99) >= 0:
            history["last_day_index"][p.name] -= 7

    HISTORY_FILE.write_text(json.dumps(history, ensure_ascii=False, indent=2), encoding="utf-8")

    lines = [f"DOMUS BETHANIAE ({date_range})", ""]
    for d in DAYS:
        s = schedule[d]
        if d == "MER":
            cant = f"Lodi: {s['CANTORE_LODI']} | Parola: Gruppo"
        elif d == "DOM":
            cant = f"Lodi: Gruppo | II Vespri: {s['CANTORE_II_VESPRI']}"
        else:
            cant = f"Lodi: {s['CANTORE_LODI']} | Euc/Vesp: {s['CANTORE_EUC_VESP']}"

        if d == "DOM":
            lit = f"Acc 1/2: {s['ACCOLITO_1']}, {s['ACCOLITO_2']} | Incenso: {s['INCENSO']}"
        else:
            lit = f"Acc: {s['ACCOLITO']} | Lett: {s['LETTORE']}"

        pane_txt = f" | Pane: {s['PANE']}" if "PANE" in s else ""
        lines.append(f"{d}: {cant} | {lit}{pane_txt}")

    if applied_notes:
        lines.append("")
        lines.append("Враховані заміни:")
        lines.extend(f"- {n}" for n in applied_notes)

    message = "\n".join(lines)
    Path(f"rozklad_{monday.strftime('%Y-%m-%d')}.txt").write_text(message, encoding="utf-8")
    send_telegram(message)
    print(message)


if __name__ == "__main__":
    main()
