# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure menu-bar presentation functions."""

from datetime import datetime
from typing import Any


def duration_label(minutes):
    if not isinstance(minutes, int) or isinstance(minutes, bool) or minutes <= 0:
        return "janela sem duração"
    if minutes % 1440 == 0:
        return f"{minutes // 1440} d"
    if minutes % 60 == 0:
        return f"{minutes // 60} h"
    return f"{minutes} min"


def reset_label(timestamp):
    if not isinstance(timestamp, int) or isinstance(timestamp, bool) or timestamp <= 0:
        return "Renovação indisponível"
    try:
        date = datetime.fromtimestamp(timestamp).astimezone()
    except (OverflowError, OSError, ValueError):
        return "Renovação indisponível"
    return f"Renova em {date.strftime('%d/%m/%Y, %H:%M')}"


def checked_at_label(timestamp):
    if not isinstance(timestamp, int) or isinstance(timestamp, bool) or timestamp <= 0:
        return None
    try:
        return datetime.fromtimestamp(timestamp).astimezone().strftime("%H:%M")
    except (OverflowError, OSError, ValueError):
        return None


def window_label(window):
    used = window.get("usedPercent")
    used_text = f"{used}% usado" if isinstance(used, (int, float)) and not isinstance(used, bool) else "uso indisponível"
    return f"{duration_label(window.get('durationMinutes'))} · {used_text}"


def summary_label(quota):
    if quota.get("status") != "ok":
        return "SIM · —" if quota.get("simulation") else "—"
    buckets = quota.get("buckets") or []
    bucket = next((item for item in buckets if item.get("id") == "codex"), buckets[0] if buckets else None)
    session = next((item for item in (bucket or {}).get("windows", []) if item.get("durationMinutes") == 300), None)
    used = (session or {}).get("usedPercent")
    value = f"{used}%" if isinstance(used, (int, float)) and not isinstance(used, bool) else "—"
    return f"SIM · {value}" if quota.get("simulation") else value


def menu_items(quota) -> list[dict[str, Any]]:
    items = []
    if quota.get("simulation"):
        items.append({"text": "DADOS SIMULADOS", "type": "line"})
    if quota.get("status") == "error":
        items.append({"text": quota.get("message", "Cota indisponível"), "type": "line"})
    elif quota.get("status") == "loading":
        items.append({"text": quota.get("message", "Carregando…"), "type": "line"})
    else:
        if quota.get("ordinaryUsageAllowed") is False:
            items.append({"text": "Uso incluído indisponível nesta conta", "type": "line"})
        if quota.get("status") == "unavailable":
            items.append({"text": quota.get("message", "Cota indisponível"), "type": "line"})
        for bucket in quota.get("buckets") or []:
            windows = bucket.get("windows")
            if not isinstance(windows, list) or not windows:
                continue
            name = bucket.get("name")
            if not isinstance(name, str) or not name.strip():
                name = bucket.get("id") or "Cota"
            items.append({"text": str(name), "type": "header"})
            for window in windows:
                items.append({"text": window_label(window), "type": "line"})
                items.append({"text": reset_label(window.get("resetsAt")), "type": "line"})
        checked = checked_at_label(quota.get("checkedAt"))
        if checked is not None:
            items.append({"text": "", "type": "separator"})
            items.append({"text": f"Atualizado às {checked}", "type": "line"})
    items.extend(({"text": "", "type": "separator"}, {"text": "Atualizar agora", "type": "action"},
                  {"text": "Configurações…", "type": "action"}))
    if quota.get("simulation"):
        items.extend(({"text": "Simular carregamento", "type": "action"},
                      {"text": "Simular falha", "type": "action"}))
    items.append({"text": "Sair", "type": "action"})
    return items


# JS-compatible names are useful to callers ported from presentation.js.
durationLabel = duration_label
resetLabel = reset_label
windowLabel = window_label
summaryLabel = summary_label
