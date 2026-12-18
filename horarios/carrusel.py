# -*- coding: utf-8 -*-
"""
Carga del rol de carrusel (solo plantel CUA) a partir de la hoja `Carrusel_Rol`.

Mapea cada clase (liga) a sus semanas presenciales (en plantel) y semanas en
línea (virtuales), calculando las fechas reales a partir de `CARRUSEL_FECHA_INICIO`
(lunes 18 de enero de 2027).
"""
import datetime as dt
import glob
import logging
import os
from dataclasses import dataclass
from typing import Iterable

import openpyxl

from horarios.config import (
    CARRUSEL_FECHA_INICIO,
    CARRUSEL_SHEET,
    DATA_DIR,
)

MESES_ES = (
    "ene", "feb", "mar", "abr", "may", "jun",
    "jul", "ago", "sep", "oct", "nov", "dic",
)

PERIODO_TO_ID = {
    "Módulo 1": "1_8",
    "Modulo 1": "1_8",
    "Módulo 2": "9_16",
    "Modulo 2": "9_16",
}


# ═════════════════════════════════════════════════════════════
# Helpers de fechas (independientes del locale del sistema)
# ═════════════════════════════════════════════════════════════

def rango_semana(
    semana: int,
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> tuple[dt.date, dt.date, dt.date]:
    """Devuelve `(lunes, sabado, domingo)` para la semana `semana` (base 1)."""
    lunes = fecha_inicio + dt.timedelta(days=(semana - 1) * 7)
    sabado = lunes + dt.timedelta(days=5)
    domingo = lunes + dt.timedelta(days=6)
    return lunes, sabado, domingo


def formato_fecha_corta(d: dt.date) -> str:
    """Ej. `dt.date(2027, 1, 23)` -> `'23 ene'`."""
    return f"{d.day} {MESES_ES[d.month - 1]}"


def formato_fecha_larga(d: dt.date) -> str:
    """Ej. `dt.date(2027, 1, 18)` -> `'18 ene 2027'`."""
    return f"{d.day} {MESES_ES[d.month - 1]} {d.year}"


def formato_rango_semana(
    semana: int,
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> str:
    """Ej. `'18–24 ene'` o `'29 mar–4 abr'`."""
    lunes, _, domingo = rango_semana(semana, fecha_inicio)
    if lunes.month == domingo.month:
        return f"{lunes.day}–{domingo.day} {MESES_ES[domingo.month - 1]}"
    return f"{lunes.day} {MESES_ES[lunes.month - 1]}–{domingo.day} {MESES_ES[domingo.month - 1]}"


def formato_sabado(
    semana: int,
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> str:
    """Ej. `'23 ene'` (sábado de la semana indicada)."""
    _, sabado, _ = rango_semana(semana, fecha_inicio)
    return formato_fecha_corta(sabado)


def resumen_semanas(
    semanas: tuple[int, ...],
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> str:
    """Ej. `'Sem 1, 3, 5, 7 (23 ene, 6 feb, 20 feb, 6 mar)'`."""
    if not semanas:
        return "—"
    nums = ", ".join(str(w) for w in semanas)
    fechas = ", ".join(formato_sabado(w, fecha_inicio) for w in semanas)
    return f"Sem {nums} ({fechas})"


def columnas_calendario(
    semanas: Iterable[int],
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> list[dict]:
    """Columnas de semana ordenadas para la tabla calendario bajo la grilla."""
    return [
        {
            "num": w,
            "label": f"Sem {w}",
            "rango": formato_rango_semana(w, fecha_inicio),
            "sabado": f"Sáb {formato_sabado(w, fecha_inicio)}",
        }
        for w in sorted(set(semanas))
    ]


# ═════════════════════════════════════════════════════════════
# Estructuras de datos
# ═════════════════════════════════════════════════════════════

@dataclass(frozen=True)
class EntradaCarrusel:
    liga: str
    rol: str  # "A" (semanas impares presencial) o "B" (semanas pares presencial)
    periodo: str  # "Módulo 1" / "Módulo 2"
    periodo_id: str  # "1_8" / "9_16"
    sala: str
    horario: str
    materia: str
    llave_paquete: str
    alterna_con: tuple[str, ...]
    semanas_presencial: tuple[int, ...]
    semanas_linea: tuple[int, ...]
    modalidad_por_semana: dict[int, str]  # {num_semana: "P" | "V"}

    def __hash__(self) -> int:
        return hash((
            self.liga,
            self.rol,
            self.periodo,
            self.periodo_id,
            self.sala,
            self.horario,
            self.materia,
            self.llave_paquete,
            self.alterna_con,
            self.semanas_presencial,
            self.semanas_linea,
            tuple(sorted(self.modalidad_por_semana.items())),
        ))


@dataclass(frozen=True)
class ParCarrusel:
    sala: str
    horario: str
    periodo: str
    periodo_id: str
    entrada_a: EntradaCarrusel
    entrada_b: EntradaCarrusel
    semanas_activas: tuple[int, ...]


class CarruselCUA:
    """Índice de búsquedas para el rol de carrusel del plantel CUA."""

    def __init__(
        self,
        fecha_inicio: dt.date,
        por_periodo_liga: dict[tuple[str, str], EntradaCarrusel],
        por_liga: dict[str, EntradaCarrusel],
        por_paquete_asig: dict[tuple[str, str, str], EntradaCarrusel],
        pares_por_sala: dict[tuple[str, str], list[ParCarrusel]],
        pares: list[ParCarrusel],
    ):
        self.fecha_inicio = fecha_inicio
        self.por_periodo_liga = por_periodo_liga
        self.por_liga = por_liga
        self.por_paquete_asig = por_paquete_asig
        self.pares_por_sala = pares_por_sala
        self.pares = pares

    def buscar_liga(
        self,
        liga: str | None,
        periodo_id: str | None = None,
        paquetes: Iterable[str] | None = None,
        asig: str | None = None,
    ) -> EntradaCarrusel | None:
        """Busca la entrada de carrusel de una clase.

        - En periodo `1_16` siempre devuelve `None` (carrusel solo aplica a M1/M2).
        - Primero busca por `LIGA` (acotando por `periodo_id` si se indica).
        - Si no coincide, intenta fallback por `(periodo_id, paquete, asignatura)`.
        """
        if periodo_id == "1_16":
            return None

        liga_norm = _norm(liga)
        if liga_norm:
            if periodo_id:
                hit = self.por_periodo_liga.get((periodo_id, liga_norm))
                if hit is not None:
                    return hit
            else:
                hit = self.por_liga.get(liga_norm)
                if hit is not None:
                    return hit

        if periodo_id and paquetes and asig:
            asig_norm = _norm(asig)
            for pkg in paquetes:
                pkg_norm = _norm(pkg)
                if pkg_norm:
                    hit = self.por_paquete_asig.get((periodo_id, pkg_norm, asig_norm))
                    if hit is not None:
                        return hit
        return None

    def entradas_de_sala(
        self,
        salon_texto: str | None,
        periodo_id: str | None,
    ) -> list[EntradaCarrusel]:
        """Devuelve todas las entradas de carrusel de una sala en un periodo."""
        if not salon_texto or not periodo_id or periodo_id == "1_16":
            return []
        sala_code = normalizar_codigo_sala(salon_texto)
        pares = self.pares_por_sala.get((periodo_id, sala_code), [])
        vistos: dict[tuple[str, str], EntradaCarrusel] = {}
        for par in pares:
            for e in (par.entrada_a, par.entrada_b):
                clave = (e.rol, e.liga)
                if clave not in vistos:
                    vistos[clave] = e
        return sorted(vistos.values(), key=lambda e: (e.horario, e.rol, e.liga))


# ═════════════════════════════════════════════════════════════
# Helpers internos y carga desde Excel
# ═════════════════════════════════════════════════════════════

def _norm(val) -> str:
    return str(val).strip().upper() if val is not None else ""


def _extraer_asig(liga: str) -> str:
    """`'0166.LEGELEM09.001'` -> `'LEGELEM09'`."""
    partes = str(liga).strip().split(".")
    return partes[1].strip().upper() if len(partes) >= 2 else str(liga).strip().upper()


def normalizar_codigo_sala(salon_texto: str) -> str:
    """`'CUACUA-S10 - CUA-EDIFICIOA'` -> `'CUACUA-S10'`."""
    return str(salon_texto).split(" - ")[0].strip().upper()


def _merge_entrada(prev: EntradaCarrusel, nueva: EntradaCarrusel) -> EntradaCarrusel:
    """Combina entradas repetidas de la misma liga uniendo `alterna_con`."""
    if prev.rol != nueva.rol or prev.modalidad_por_semana != nueva.modalidad_por_semana:
        logging.warning(
            "Carrusel_Rol: conflicto de rol/semanas para liga %s (%s vs %s); se conserva la primera.",
            prev.liga, prev.rol, nueva.rol,
        )
        return prev
    alternas = tuple(dict.fromkeys((*prev.alterna_con, *nueva.alterna_con)))
    return EntradaCarrusel(
        liga=prev.liga,
        rol=prev.rol,
        periodo=prev.periodo,
        periodo_id=prev.periodo_id,
        sala=prev.sala,
        horario=prev.horario,
        materia=prev.materia,
        llave_paquete=prev.llave_paquete,
        alterna_con=alternas,
        semanas_presencial=prev.semanas_presencial,
        semanas_linea=prev.semanas_linea,
        modalidad_por_semana=prev.modalidad_por_semana,
    )


def find_carrusel_excel(data_dir: str = DATA_DIR) -> str | None:
    """Localiza el Excel de factibilidad con carrusel dentro de `data_dir`."""
    if not data_dir or not os.path.isdir(data_dir):
        return None
    candidatos = [
        f for f in glob.glob(os.path.join(data_dir, "*.xlsx"))
        if not os.path.basename(f).startswith("~$")
    ]
    if not candidatos:
        return None
    preferidos = [
        f for f in candidatos
        if "carrusel" in os.path.basename(f).lower() or "factibilidad" in os.path.basename(f).lower()
    ]
    pool = preferidos or candidatos
    return max(pool, key=os.path.getmtime)


def _find_header_row(ws) -> tuple[int, dict[str, int]] | tuple[None, None]:
    for r_idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
        norm_cells = [str(c).strip() if c is not None else "" for c in row]
        if "Sala" in norm_cells and "Sem 1" in norm_cells:
            col_map = {name: i for i, name in enumerate(norm_cells) if name}
            return r_idx, col_map
    return None, None


def _cell(row: tuple, col_map: dict[str, int], nombre: str):
    idx = col_map.get(nombre)
    if idx is None or idx >= len(row):
        return None
    return row[idx]


def cargar_carrusel_cua(
    path: str | None = None,
    fecha_inicio: dt.date = CARRUSEL_FECHA_INICIO,
) -> CarruselCUA | None:
    """Carga la hoja `Carrusel_Rol` del archivo de factibilidad de CUA.

    Devuelve `None` (con advertencia) si no se encuentra archivo u hoja válida.
    """
    xlsx_path = path or find_carrusel_excel()
    if not xlsx_path or not os.path.exists(xlsx_path):
        logging.warning("No se encontró archivo de factibilidad/carrusel en '%s'.", DATA_DIR)
        return None

    wb = openpyxl.load_workbook(xlsx_path, data_only=True, read_only=True)
    try:
        if CARRUSEL_SHEET not in wb.sheetnames:
            logging.warning(
                "El archivo '%s' no contiene la hoja '%s'.",
                xlsx_path, CARRUSEL_SHEET,
            )
            return None
        ws = wb[CARRUSEL_SHEET]
        header_row, col_map = _find_header_row(ws)
        if header_row is None or col_map is None:
            logging.warning(
                "No se encontró la fila de encabezados en '%s' (%s).",
                xlsx_path, CARRUSEL_SHEET,
            )
            return None

        sem_cols = [
            (w, col_map[f"Sem {w}"])
            for w in range(1, 17)
            if f"Sem {w}" in col_map
        ]

        por_periodo_liga: dict[tuple[str, str], EntradaCarrusel] = {}
        por_liga: dict[str, EntradaCarrusel] = {}
        por_paquete_asig: dict[tuple[str, str, str], EntradaCarrusel] = {}
        pares_por_sala: dict[tuple[str, str], list[ParCarrusel]] = {}
        pares: list[ParCarrusel] = []

        for row in ws.iter_rows(min_row=header_row + 1, values_only=True):
            sala = _cell(row, col_map, "Sala")
            horario = _cell(row, col_map, "Horario")
            periodo = _cell(row, col_map, "Periodo")
            liga_a = _cell(row, col_map, "Grupo A (semanas impares)")
            liga_b = _cell(row, col_map, "Grupo B (semanas pares)")

            if not (sala and horario and liga_a and liga_b):
                continue

            sala_s = str(sala).strip()
            horario_s = str(horario).strip()
            periodo_s = str(periodo).strip() if periodo else ""
            periodo_id = PERIODO_TO_ID.get(periodo_s, "")
            liga_a_s = str(liga_a).strip()
            liga_b_s = str(liga_b).strip()

            paq_a = str(_cell(row, col_map, "Llave del paquete A") or "").strip()
            mat_a = str(_cell(row, col_map, "Materia A") or "").strip()
            paq_b = str(_cell(row, col_map, "Llave del paquete B") or "").strip()
            mat_b = str(_cell(row, col_map, "Materia B") or "").strip()

            pres_a, virt_a, mod_a = [], [], {}
            pres_b, virt_b, mod_b = [], [], {}
            semanas_activas = []

            for w, c_idx in sem_cols:
                raw_val = row[c_idx] if c_idx < len(row) else None
                marca = _norm(raw_val)
                if marca == "A":
                    semanas_activas.append(w)
                    pres_a.append(w)
                    mod_a[w] = "P"
                    virt_b.append(w)
                    mod_b[w] = "V"
                elif marca == "B":
                    semanas_activas.append(w)
                    virt_a.append(w)
                    mod_a[w] = "V"
                    pres_b.append(w)
                    mod_b[w] = "P"

            entrada_a = EntradaCarrusel(
                liga=liga_a_s,
                rol="A",
                periodo=periodo_s,
                periodo_id=periodo_id,
                sala=sala_s,
                horario=horario_s,
                materia=mat_a,
                llave_paquete=paq_a,
                alterna_con=(liga_b_s,),
                semanas_presencial=tuple(pres_a),
                semanas_linea=tuple(virt_a),
                modalidad_por_semana=mod_a,
            )
            entrada_b = EntradaCarrusel(
                liga=liga_b_s,
                rol="B",
                periodo=periodo_s,
                periodo_id=periodo_id,
                sala=sala_s,
                horario=horario_s,
                materia=mat_b,
                llave_paquete=paq_b,
                alterna_con=(liga_a_s,),
                semanas_presencial=tuple(pres_b),
                semanas_linea=tuple(virt_b),
                modalidad_por_semana=mod_b,
            )

            for e in (entrada_a, entrada_b):
                k_pl = (e.periodo_id, _norm(e.liga))
                merged = _merge_entrada(por_periodo_liga[k_pl], e) if k_pl in por_periodo_liga else e
                por_periodo_liga[k_pl] = merged
                por_liga[_norm(e.liga)] = merged
                if e.periodo_id and e.llave_paquete:
                    k_pa = (e.periodo_id, _norm(e.llave_paquete), _extraer_asig(e.liga))
                    por_paquete_asig[k_pa] = merged

            par = ParCarrusel(
                sala=sala_s,
                horario=horario_s,
                periodo=periodo_s,
                periodo_id=periodo_id,
                entrada_a=entrada_a,
                entrada_b=entrada_b,
                semanas_activas=tuple(semanas_activas),
            )
            pares.append(par)
            sala_key = (periodo_id, normalizar_codigo_sala(sala_s))
            pares_por_sala.setdefault(sala_key, []).append(par)

        # Actualizar referencias en pares con las entradas fusionadas (para alterna_con completo)
        pares_merged = []
        pares_por_sala_merged: dict[tuple[str, str], list[ParCarrusel]] = {}
        for par in pares:
            ea = por_periodo_liga[(par.periodo_id, _norm(par.entrada_a.liga))]
            eb = por_periodo_liga[(par.periodo_id, _norm(par.entrada_b.liga))]
            pm = ParCarrusel(
                sala=par.sala,
                horario=par.horario,
                periodo=par.periodo,
                periodo_id=par.periodo_id,
                entrada_a=ea,
                entrada_b=eb,
                semanas_activas=par.semanas_activas,
            )
            pares_merged.append(pm)
            sk = (par.periodo_id, normalizar_codigo_sala(par.sala))
            pares_por_sala_merged.setdefault(sk, []).append(pm)

        logging.info(
            "Carrusel CUA cargado desde '%s': %d pares, %d ligas únicas (inicio: %s).",
            os.path.basename(xlsx_path), len(pares_merged), len(por_liga),
            formato_fecha_larga(fecha_inicio),
        )
        return CarruselCUA(
            fecha_inicio=fecha_inicio,
            por_periodo_liga=por_periodo_liga,
            por_liga=por_liga,
            por_paquete_asig=por_paquete_asig,
            pares_por_sala=pares_por_sala_merged,
            pares=pares_merged,
        )
    finally:
        wb.close()
