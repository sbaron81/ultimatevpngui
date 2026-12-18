"""Utilitários de baixo nível (Linux/procfs): hora de início de processo,
nome de interface a partir de uma tabela de rotas e estatísticas de tráfego.

Tudo aqui é best-effort: qualquer falha retorna None em vez de lançar
exceção, já que essas informações são só um complemento visual na GUI.
"""
from __future__ import annotations

import os
import re
from datetime import datetime
from typing import Optional

_DEV_RE = re.compile(r"\bdev\s+(\S+)")


def process_start_time(pid: int) -> Optional[datetime]:
    """Hora em que o processo com este PID foi iniciado, via /proc."""
    try:
        with open("/proc/stat") as f:
            btime = next(int(line.split()[1]) for line in f if line.startswith("btime"))
        with open(f"/proc/{pid}/stat") as f:
            content = f.read()
        # campos de /proc/[pid]/stat são separados por espaço, mas o campo 2
        # (comm) vem entre parênteses e pode conter espaços — por isso
        # cortamos a partir do último ')'.
        after = content.rsplit(")", 1)[1].split()
        starttime_ticks = int(after[19])  # campo 22 (starttime), 0-indexado a partir do campo 3
        clk_tck = os.sysconf("SC_CLK_TCK")
        return datetime.fromtimestamp(btime + starttime_ticks / clk_tck)
    except Exception:
        return None


def extract_interface(routes_text: str) -> Optional[str]:
    m = _DEV_RE.search(routes_text or "")
    return m.group(1) if m else None


def read_iface_stats(iface: str) -> Optional[tuple[int, int]]:
    """Retorna (rx_bytes, tx_bytes) de /proc/net/dev para a interface."""
    try:
        with open("/proc/net/dev") as f:
            for line in f:
                if ":" not in line:
                    continue
                name, rest = line.split(":", 1)
                if name.strip() == iface:
                    fields = rest.split()
                    return int(fields[0]), int(fields[8])
    except Exception:
        pass
    return None


def format_bytes(n: Optional[int]) -> str:
    if n is None:
        return "-"
    value = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if value < 1024:
            return f"{value:.0f} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{value:.1f} TB"


def format_started(start: datetime) -> tuple[str, str]:
    """Retorna (quando, tempo_ativo) formatados para exibição."""
    now = datetime.now()
    if start.date() == now.date():
        when = f"hoje às {start.strftime('%H:%M:%S')}"
    else:
        when = start.strftime("%d/%m/%Y às %H:%M:%S")

    total_seconds = max(0, int((now - start).total_seconds()))
    h, rem = divmod(total_seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        uptime = f"{h}h {m}min"
    elif m:
        uptime = f"{m}min {s}s"
    else:
        uptime = f"{s}s"
    return when, uptime
