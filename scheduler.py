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

    # 1. PANE — LUN, MAR, GIO, VEN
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
                    record_assignment(history, weekly_points_x2, weekly_roles, p.name, "cantore", day_idx)

            if not is_role_cancelled({"accolito"}, canc_roles):
                p = pick_person(
                    "ACCOLITO", "accolito", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                )
                schedule[d]["ACCOLITO"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, weekly_roles, p.name, "accolito", day_idx)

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
                record_assignment(history, weekly_points_x2, weekly_roles, p.name, "cantore", day_idx)

            for slot_name in ("ACCOLITO_1", "ACCOLITO_2"):
                if not is_role_cancelled({"accolito"}, canc_roles):
                    p = pick_person(
                        slot_name, "accolito", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                    )
                    schedule[d][slot_name] = p.name
                    used_today[d].add(p.name)
                    record_assignment(history, weekly_points_x2, weekly_roles, p.name, "accolito", day_idx)

            if not is_role_cancelled({"incenso"}, canc_roles):
                p = pick_person(
                    "INCENSO", "incenso", day_idx, used_today[d], weekly_points_x2, weekly_roles, history, True
                )
                schedule[d]["INCENSO"] = p.name
                used_today[d].add(p.name)
                record_assignment(history, weekly_points_x2, weekly_roles, p.name, "incenso", day_idx)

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
