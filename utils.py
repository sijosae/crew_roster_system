def get_admin_extra_memos():
    sh = get_db_connection()
    try:
        ws = sh.worksheet("admin_memo")
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title="admin_memo", rows=10, cols=2)
        return []
    except Exception:
        return []

    try:
        values = ws.get("A2:B")
    except Exception:
        try:
            all_vals = ws.get_all_values()
            values = all_vals[1:] if len(all_vals) > 1 else []
        except Exception:
            return []

    items = []
    for row in values or []:
        title = str(row[0]) if len(row) > 0 else ""
        content = str(row[1]) if len(row) > 1 else ""
        if title.strip() or content.strip():
            items.append({"title": title, "content": content})
    return items

def save_admin_extra_memos(items):
    sh = get_db_connection()
    try:
        ws = sh.worksheet("admin_memo")
    except gspread.exceptions.WorksheetNotFound:
        ws = sh.add_worksheet(title="admin_memo", rows=10, cols=2)

    cleaned = []
    for item in items or []:
        title = str(item.get("title", "")).strip()
        content = str(item.get("content", ""))
        if title or content.strip():
            cleaned.append([title, content])

    try:
        prev_vals = ws.get("A2:B") or []
    except Exception:
        try:
            all_vals = ws.get_all_values()
            prev_vals = all_vals[1:] if len(all_vals) > 1 else []
        except Exception:
            prev_vals = []

    clear_rows = max(len(prev_vals), len(cleaned), 1)
    padded = cleaned + [["", ""]] * (clear_rows - len(cleaned))
    end_row = 1 + clear_rows
    range_str = f"A2:B{end_row}"
    try:
        ws.update(values=padded, range_name=range_str, value_input_option='RAW')
    except TypeError:
        ws.update(range_str, padded, value_input_option='RAW')
