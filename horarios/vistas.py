# -*- coding: utf-8 -*-
"""
Vistas HTML de una sede: una grilla semanal por cada…

* BLOQUE UTC  → carpeta `grupos/`
* DOCENTE     → carpeta `docentes/`
* SALÓN       → carpeta `salones/`

Cada vista sigue el mismo patrón:
  1. agrupar las filas de la sede según la vista,
  2. acumular, por (día, inicio, fin), los datos a mostrar en la celda,
  3. armar la grilla con `construir_grilla` y renderizar la plantilla.
"""
import datetime as dt
import html as html_lib
import pathlib
from collections import defaultdict
from dataclasses import dataclass

import jinja2
import pandas as pd

from horarios.bloques import split_blocks
from horarios.carga import SalonesMap
from horarios.carrusel import (
    CarruselCUA,
    EntradaCarrusel,
    columnas_calendario,
    formato_fecha_larga,
)
from horarios.config import (
    CARRUSEL_FECHA_INICIO,
    CARRUSEL_PLANTEL,
    DIA_LETRA,
    HORA_FIN,
    HORA_INICIO,
    TURNOS,
)
from horarios.grilla import construir_grilla, docente_fmt, parse_group_schedule, unir
from horarios.utils import formato_sala, limpiar_texto, slugify, split_lista, valor_predominante


@dataclass
class ContextoSede:
    """Todo lo que necesitan las vistas para generar los HTML de una sede."""
    sede: str
    df: pd.DataFrame
    salones_map: SalonesMap
    template: jinja2.Template
    logo_b64: str
    carrusel: CarruselCUA | None = None
    periodo_id: str | None = None

    @property
    def slug(self) -> str:
        return slugify(self.sede)

    def resolver_salon(self, row: pd.Series, dia: str) -> str | None:
        """Salón real de la sesión (reporte Secciones) o, si falta, el salón único de la liga."""
        liga = str(row.get("LIGA")).strip()
        sala = self.salones_map.get((str(self.sede), liga, dia))
        if sala is None and pd.notna(row.get("SALA")):
            sala = formato_sala(row.get("SALA"), row.get("EDIFICIO"))
        return sala

    def render(
        self,
        turno,
        titulo: str,
        grid: list[dict],
        etiqueta: str = "GRUPO",
        subtitulo_turno: str | None = None,
        carrusel_info: dict | None = None,
    ) -> str:
        titulo_encabezado = f"TURNO: {turno} - {self.sede}"
        if subtitulo_turno:
            titulo_encabezado = f"{titulo_encabezado} · {subtitulo_turno}"
        html = self.template.render(
            logo=self.logo_b64,
            titulo_turno=titulo_encabezado,
            grupo=titulo,
            dias=list(DIA_LETRA.values()),
            filas=grid,
            carrusel_info=carrusel_info,
        )
        if etiqueta != "GRUPO":
            html = html.replace("GRUPO:", f"{etiqueta}:")
            html = html.replace("<title>Horario Grupo", f"<title>Horario {etiqueta.capitalize()}")
        return html



# ═════════════════════════════════════════════════════════════
# Helpers de acumulación
# ═════════════════════════════════════════════════════════════

def _nuevo_contenido(*campos: str) -> defaultdict:
    return defaultdict(lambda: {c: set() for c in campos})


def _texto(row: pd.Series, col: str) -> str | None:
    """Valor de la columna como str, o None si está vacío."""
    v = row.get(col)
    return str(v) if pd.notna(v) else None


def _agregar(contenido: defaultdict, clave, campo: str, valor) -> None:
    """Agrega `valor` a la celda solo si existe (no crea celdas vacías)."""
    if valor is not None:
        contenido[clave][campo].add(valor)


def _bloques_de_fila(row: pd.Series) -> list[str]:
    return [tok.strip() for tok in str(row.get("UTC_BLOCK", "")).split(",") if str(tok).strip()]


def _hora_fin(fines: list[str]) -> str:
    """La grilla llega al menos hasta HORA_FIN, o más si alguna sesión termina después."""
    return max(max(fines), HORA_FIN) if fines else HORA_FIN


# ═════════════════════════════════════════════════════════════
# Helpers de carrusel (solo plantel CUA)
# ═════════════════════════════════════════════════════════════

def _fecha_inicio_carrusel(ctx: ContextoSede) -> dt.date:
    return ctx.carrusel.fecha_inicio if ctx.carrusel else CARRUSEL_FECHA_INICIO


def _buscar_carrusel_fila(ctx: ContextoSede, row: pd.Series, dia_letra: str) -> EntradaCarrusel | None:
    """Devuelve la entrada de carrusel de una sesión sabatina en CUA, o None."""
    if ctx.carrusel is None:
        return None
    if str(ctx.sede).strip().upper() != CARRUSEL_PLANTEL:
        return None
    if dia_letra != "S":
        return None
    liga = _texto(row, "LIGA")
    paquetes = split_lista(row.get("PAQUETE")) if "PAQUETE" in row.index else None
    asig = _texto(row, "ASIGNATURA")
    return ctx.carrusel.buscar_liga(liga, periodo_id=ctx.periodo_id, paquetes=paquetes, asig=asig)


def _construir_carrusel_info(
    registros: list[tuple[EntradaCarrusel, str, str, str]],
    col_detalle: str,
    fecha_inicio: dt.date,
) -> dict | None:
    """Arma el diccionario `carrusel_info` para la tabla calendario sobre la grilla.

    Cada elemento de `registros` es `(entrada, horario_fallback, detalle_html, sala_txt)`.
    """
    if not registros:
        return None

    dedup: dict[tuple[str, str], tuple[EntradaCarrusel, str, str, str]] = {}
    for entrada, horario_fb, detalle_html, sala_txt in registros:
        clave = (entrada.rol, entrada.liga)
        if clave not in dedup:
            dedup[clave] = (entrada, horario_fb, detalle_html, sala_txt)

    semanas_set: set[int] = set()
    for entrada, _, _, _ in dedup.values():
        semanas_set.update(entrada.modalidad_por_semana.keys())
    if not semanas_set:
        return None

    semanas_cols = columnas_calendario(semanas_set, fecha_inicio)
    items_ordenados = sorted(
        dedup.values(),
        key=lambda item: (item[1] or item[0].horario, item[0].rol, item[0].liga),
    )
    filas = []
    for entrada, horario_fb, detalle_html, sala_txt in items_ordenados:
        estados = [entrada.modalidad_por_semana.get(c["num"], "") for c in semanas_cols]
        hora_real = horario_fb or entrada.horario
        filas.append({
            "horario": f"Sáb {hora_real}" if hora_real and not hora_real.startswith("Sáb") else hora_real,
            "detalle": detalle_html,
            "sala": sala_txt or entrada.sala,
            "estados": estados,
        })

    return {
        "fecha_inicio_txt": formato_fecha_larga(fecha_inicio),
        "col_detalle": col_detalle,
        "semanas": semanas_cols,
        "filas": filas,
    }


def _detalle_html(titulo: str, subtitulo: str | None = None) -> str:
    base = f"<b>{html_lib.escape(titulo)}</b>"
    if subtitulo:
        return f"{base}<br><span style='font-size:10px;color:#4b5563;'>{html_lib.escape(subtitulo)}</span>"
    return base


# ═════════════════════════════════════════════════════════════
# Vista por BLOQUE UTC
# ═════════════════════════════════════════════════════════════

def _celda_bloque(info: dict) -> str:
    return (
        f"<b>{unir(info['asig'])}</b><br>"
        f"{unir(info['alias'])}<br>"
        f"{docente_fmt(list(info['docentes']))}<br>"
        f"{unir(info['sala'])}"
    )


def generar_vista_bloques(
    ctx: ContextoSede,
    out_dir: pathlib.Path,
    subtitulo_turno: str | None = None,
) -> None:
    df = ctx.df
    fecha_inicio = _fecha_inicio_carrusel(ctx)
    for bloque in split_blocks(df["UTC_BLOCK"]):
        mask = df["UTC_BLOCK"].astype(str).apply(
            lambda s: any(tok.strip() == bloque for tok in str(s).split(","))
        )
        dfg = df[mask]

        turno = valor_predominante(dfg["JORNADA"], "GEN")
        h_ini, h_fin = TURNOS.get(str(turno), (HORA_INICIO, HORA_FIN))

        contenido = _nuevo_contenido("docentes", "sala", "asig", "alias")
        carrusel_regs: list[tuple[EntradaCarrusel, str, str, str]] = []
        for _, r in dfg.iterrows():
            for d, start, end in parse_group_schedule(r["GROUP_SCHEDULE"]):
                clave = (DIA_LETRA.get(d, d), start, end)
                salon = ctx.resolver_salon(r, d) or None
                _agregar(contenido, clave, "docentes", _texto(r, "DOCENTE_NOMBRE"))
                _agregar(contenido, clave, "sala", salon)
                _agregar(contenido, clave, "asig", _texto(r, "ASIGNATURA"))
                _agregar(contenido, clave, "alias", _texto(r, "NOMBRE"))
                entrada = _buscar_carrusel_fila(ctx, r, d)
                if entrada is not None:
                    titulo_mat = _texto(r, "NOMBRE") or entrada.materia or (_texto(r, "ASIGNATURA") or "")
                    sub = f"{_texto(r, 'ASIGNATURA') or ''} · {entrada.liga}".strip(" ·")
                    carrusel_regs.append((
                        entrada,
                        f"{start}-{end}",
                        _detalle_html(titulo_mat, sub),
                        salon or entrada.sala,
                    ))

        grid = construir_grilla(contenido, h_ini, h_fin, _celda_bloque)
        carrusel_info = _construir_carrusel_info(carrusel_regs, "Materia / Liga", fecha_inicio)
        # Se usa el identificador original del bloque para evitar colisiones entre variantes.
        html = ctx.render(
            turno,
            bloque,
            grid,
            subtitulo_turno=subtitulo_turno,
            carrusel_info=carrusel_info,
        )
        (out_dir / f"{ctx.slug}_{slugify(bloque)}.html").write_text(html, "utf8")



# ═════════════════════════════════════════════════════════════
# Vista por DOCENTE
# ═════════════════════════════════════════════════════════════

def _celda_docente(info: dict) -> str:
    bloques = unir(info["bloques"]) if info["bloques"] else "(sin bloque)"
    return (
        f"<b>{bloques}</b><br>"
        f"{unir(info['asig'])}<br>"
        f"{unir(info['alias'])}<br>"
        f"{unir(info['sala'])}"
    )


def generar_vista_docentes(
    ctx: ContextoSede,
    out_dir: pathlib.Path,
    modulo_nombre: str | None = None,
    sufijo_archivo: str | None = None,
) -> None:
    fecha_inicio = _fecha_inicio_carrusel(ctx)
    df_doc = ctx.df.copy()

    def _clave_docente(row: pd.Series) -> str:
        did = limpiar_texto(row.get("DOCENTE_ID"))
        if did:
            return did
        nom = limpiar_texto(row.get("DOCENTE_NOMBRE"))
        if nom and nom.upper() not in ("SIN DOCENTE", "SIN DOCENTE ASIGNADO"):
            return f"SIN_ID_{nom}"
        return ""

    df_doc["_DOC_KEY"] = df_doc.apply(_clave_docente, axis=1)
    df_doc = df_doc[df_doc["_DOC_KEY"] != ""]

    # Se agrupa por ID DOCENTE normalizado (único) y no por nombre, para no mezclar
    # docentes distintos que compartan el mismo nombre. Si falta el ID pero existe
    # un nombre válido, se agrupa por ese nombre para no omitir al profesor.
    for doc_key, dfd in df_doc.groupby("_DOC_KEY"):
        es_sin_id = str(doc_key).startswith("SIN_ID_")
        doc_id = "" if es_sin_id else str(doc_key)

        nombres = dfd["DOCENTE_NOMBRE"].map(limpiar_texto)
        nombres = nombres[nombres != ""]
        doc_nombre = nombres.mode().iat[0] if not nombres.empty else doc_id

        fines = [e for gs in dfd["GROUP_SCHEDULE"].dropna().astype(str) for (_, _, e) in parse_group_schedule(gs)]
        h_ini, h_fin = HORA_INICIO, _hora_fin(fines)

        contenido = _nuevo_contenido("bloques", "asig", "alias", "sala")
        carrusel_regs: list[tuple[EntradaCarrusel, str, str, str]] = []
        for _, r in dfd.iterrows():
            bloques = _bloques_de_fila(r)
            for d, start, end in parse_group_schedule(r["GROUP_SCHEDULE"]):
                clave = (DIA_LETRA.get(d, d), start, end)
                salon = ctx.resolver_salon(r, d) or None
                for b in bloques:
                    _agregar(contenido, clave, "bloques", b)
                _agregar(contenido, clave, "asig", _texto(r, "ASIGNATURA"))
                _agregar(contenido, clave, "alias", _texto(r, "NOMBRE"))
                _agregar(contenido, clave, "sala", salon)
                entrada = _buscar_carrusel_fila(ctx, r, d)
                if entrada is not None:
                    titulo_mat = _texto(r, "NOMBRE") or entrada.materia or (_texto(r, "ASIGNATURA") or "")
                    blq_txt = ", ".join(bloques)
                    sub = f"{blq_txt} · {entrada.liga}".strip(" ·")
                    carrusel_regs.append((
                        entrada,
                        f"{start}-{end}",
                        _detalle_html(titulo_mat, sub),
                        salon or entrada.sala,
                    ))

        grid = construir_grilla(contenido, h_ini, h_fin, _celda_docente)
        carrusel_info = _construir_carrusel_info(carrusel_regs, "Materia / Bloque / Liga", fecha_inicio)
        jornadas = sorted({j for j in dfd["JORNADA"].map(limpiar_texto) if j})
        turno = " / ".join(jornadas) if jornadas else "MIXTO"
        html = ctx.render(
            turno,
            str(doc_nombre),
            grid,
            etiqueta="DOCENTE",
            subtitulo_turno=modulo_nombre,
            carrusel_info=carrusel_info,
        )
        # Nombre de archivo basado en nombre, ID (si existe) y sufijo de módulo si aplica
        partes = [str(doc_nombre)]
        if doc_id:
            partes.append(doc_id)
        if sufijo_archivo:
            partes.append(str(sufijo_archivo))
        nombre_archivo = slugify("_".join(partes))
        (out_dir / f"{nombre_archivo}_{ctx.slug}.html").write_text(html, "utf8")



# ═════════════════════════════════════════════════════════════
# Vista por SALÓN
# ═════════════════════════════════════════════════════════════

def _celda_salon(info: dict) -> str:
    carrusel_items: dict = info["carrusel_items"]
    sin_carrusel_slots: dict = info["sin_carrusel_slots"]
    mostrar_horario = info.get("merged", False) or (len(carrusel_items) + len(sin_carrusel_slots)) > 1
    if carrusel_items or len(sin_carrusel_slots) > 1:
        partes = []
        entradas_vis = []
        for (rol, liga, hora_slot), slot in carrusel_items.items():
            entradas_vis.append((hora_slot, rol, liga, "C", slot))
        for (hora_slot, asig_key), slot in sin_carrusel_slots.items():
            entradas_vis.append((hora_slot, "Z", asig_key, "N", slot))

        for hora_slot, _rol, _key, _tipo, slot in sorted(entradas_vis, key=lambda x: (x[0], x[1], x[2])):
            bloques = unir(slot["bloques"]) if slot["bloques"] else "(sin bloque)"
            time_html = f'<span class="slot-time">{html_lib.escape(hora_slot)}</span><br>' if mostrar_horario and hora_slot else ""
            partes.append(
                f'<div class="carrusel-slot">'
                f'{time_html}'
                f'<b>{bloques}</b><br>'
                f'{unir(slot["asig"])}<br>'
                f'{unir(slot["alias"])}<br>'
                f'{docente_fmt(list(slot["docentes"]))}'
                f'</div>'
            )
        return "".join(partes)

    bloques = unir(info["bloques"]) if info["bloques"] else "(sin bloque)"
    return (
        f"<b>{bloques}</b><br>"
        f"{unir(info['asig'])}<br>"
        f"{unir(info['alias'])}<br>"
        f"{docente_fmt(list(info['docentes']))}"
    )


def _nuevo_contenido_salon() -> defaultdict:
    return defaultdict(
        lambda: {
            "bloques": set(),
            "asig": set(),
            "alias": set(),
            "docentes": set(),
            "carrusel_items": {},
            "sin_carrusel_slots": {},
            "merged": False,
        }
    )


def _fusionar_solapes_salon(contenido: dict) -> dict:
    """Fusiona franjas parcialmente solapadas del mismo día en una sola celda válida.

    Evita que `construir_grilla` sobreescriba celdas o corrompa `rowspan` cuando dos
    sesiones comparten un salón con horarios solapados pero no idénticos (p. ej.
    `08:00-11:00`, `10:00-12:00`, `11:00-14:00`, `12:00-14:00`).
    """
    por_dia: dict[str, list[tuple[str, str, dict]]] = defaultdict(list)
    for (dia, start, end), info in contenido.items():
        por_dia[dia].append((start, end, info))

    resultado: dict = {}
    for dia, items in por_dia.items():
        items.sort(key=lambda x: (x[0], x[1]))
        grupos: list[list[tuple[str, str, dict]]] = []
        cur_end = ""
        for start, end, info in items:
            if not grupos or start >= cur_end:
                grupos.append([(start, end, info)])
                cur_end = end
            else:
                grupos[-1].append((start, end, info))
                if end > cur_end:
                    cur_end = end

        for grp in grupos:
            if len(grp) == 1:
                s, e, info = grp[0]
                resultado[(dia, s, e)] = info
                continue
            min_s = min(s for s, _, _ in grp)
            max_e = max(e for _, e, _ in grp)
            merged = {
                "bloques": set(),
                "asig": set(),
                "alias": set(),
                "docentes": set(),
                "carrusel_items": {},
                "sin_carrusel_slots": {},
                "merged": True,
            }
            for _s, _e, info in grp:
                merged["bloques"].update(info["bloques"])
                merged["asig"].update(info["asig"])
                merged["alias"].update(info["alias"])
                merged["docentes"].update(info["docentes"])
                for k, slot in info["carrusel_items"].items():
                    dst = merged["carrusel_items"].setdefault(
                        k,
                        {"entrada": slot["entrada"], "bloques": set(), "asig": set(), "alias": set(), "docentes": set()},
                    )
                    dst["bloques"].update(slot["bloques"])
                    dst["asig"].update(slot["asig"])
                    dst["alias"].update(slot["alias"])
                    dst["docentes"].update(slot["docentes"])
                for k, slot in info["sin_carrusel_slots"].items():
                    dst = merged["sin_carrusel_slots"].setdefault(
                        k,
                        {"bloques": set(), "asig": set(), "alias": set(), "docentes": set()},
                    )
                    dst["bloques"].update(slot["bloques"])
                    dst["asig"].update(slot["asig"])
                    dst["alias"].update(slot["alias"])
                    dst["docentes"].update(slot["docentes"])
            resultado[(dia, min_s, max_e)] = merged
    return resultado


def generar_vista_salones(
    ctx: ContextoSede,
    out_dir: pathlib.Path,
    subtitulo_turno: str | None = None,
) -> None:
    fecha_inicio = _fecha_inicio_carrusel(ctx)
    # {salón: [(letra_día, inicio, fin, fila), …]}
    sesiones_por_salon = defaultdict(list)
    for _, r in ctx.df.iterrows():
        for d, start, end in parse_group_schedule(r["GROUP_SCHEDULE"]):
            salon = ctx.resolver_salon(r, d)
            if salon:
                sesiones_por_salon[salon].append((d, start, end, r))

    for salon, sesiones in sorted(sesiones_por_salon.items()):
        h_ini, h_fin = HORA_INICIO, _hora_fin([end for (_, _, end, _) in sesiones])

        contenido = _nuevo_contenido_salon()
        carrusel_regs: list[tuple[EntradaCarrusel, str, str, str]] = []
        entradas_presentes: set[tuple[str, str]] = set()
        for d, start, end, r in sesiones:
            clave = (DIA_LETRA.get(d, d), start, end)
            hora_slot = f"{start}-{end}"
            bloques = _bloques_de_fila(r)
            asig = _texto(r, "ASIGNATURA")
            alias = _texto(r, "NOMBRE")
            docente = _texto(r, "DOCENTE_NOMBRE")

            for b in bloques:
                _agregar(contenido, clave, "bloques", b)
            _agregar(contenido, clave, "asig", asig)
            _agregar(contenido, clave, "alias", alias)
            _agregar(contenido, clave, "docentes", docente)

            entrada = _buscar_carrusel_fila(ctx, r, d)
            if entrada is not None:
                c_key = (entrada.rol, entrada.liga, hora_slot)
                slot = contenido[clave]["carrusel_items"].setdefault(
                    c_key,
                    {"entrada": entrada, "bloques": set(), "asig": set(), "alias": set(), "docentes": set()},
                )
                for b in bloques:
                    slot["bloques"].add(b)
                if asig is not None:
                    slot["asig"].add(asig)
                if alias is not None:
                    slot["alias"].add(alias)
                if docente is not None:
                    slot["docentes"].add(docente)

                entradas_presentes.add((entrada.rol, entrada.liga))
                titulo_mat = alias or entrada.materia or (asig or "")
                blq_txt = ", ".join(bloques)
                sub = f"{blq_txt} · {entrada.liga}".strip(" ·")
                carrusel_regs.append((
                    entrada,
                    hora_slot,
                    _detalle_html(titulo_mat, sub),
                    salon,
                ))
            else:
                sc_key = (hora_slot, asig or "")
                sc = contenido[clave]["sin_carrusel_slots"].setdefault(
                    sc_key,
                    {"bloques": set(), "asig": set(), "alias": set(), "docentes": set()},
                )
                for b in bloques:
                    sc["bloques"].add(b)
                if asig is not None:
                    sc["asig"].add(asig)
                if alias is not None:
                    sc["alias"].add(alias)
                if docente is not None:
                    sc["docentes"].add(docente)

        # Complementar la tabla calendario del salón con la pareja de carrusel (A y B)
        if ctx.carrusel is not None and str(ctx.sede).strip().upper() == CARRUSEL_PLANTEL:
            for entrada in ctx.carrusel.entradas_de_sala(salon, ctx.periodo_id):
                c_key = (entrada.rol, entrada.liga)
                if c_key not in entradas_presentes:
                    sub = f"{entrada.llave_paquete} · {entrada.liga}".strip(" ·")
                    carrusel_regs.append((
                        entrada,
                        entrada.horario,
                        _detalle_html(entrada.materia or entrada.liga, sub),
                        salon,
                    ))

        contenido_sin_solapes = _fusionar_solapes_salon(contenido)
        grid = construir_grilla(contenido_sin_solapes, h_ini, h_fin, _celda_salon)
        carrusel_info = _construir_carrusel_info(carrusel_regs, "Materia / Bloque / Liga", fecha_inicio)
        turno = valor_predominante(ctx.df["JORNADA"], "MIXTO")
        html = ctx.render(
            turno,
            str(salon),
            grid,
            etiqueta="SALÓN",
            subtitulo_turno=subtitulo_turno,
            carrusel_info=carrusel_info,
        )
        (out_dir / f"{ctx.slug}_{slugify(salon)}.html").write_text(html, "utf8")

