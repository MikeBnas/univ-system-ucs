from datetime import datetime
from io import BytesIO
import pandas as pd
import streamlit as st
from database import db_conectada, get_db


def _norm_cedula(valor):
  """Normaliza la cédula a string limpio de solo dígitos para cruzar colecciones."""
  if valor is None:
    return ""
  texto = str(valor).strip()
  digitos = "".join(c for c in texto if c.isdigit())
  return digitos if digitos else texto


def _norm_trayecto(valor):
  """Normaliza 'Trayecto I' -> 'I' para filtros consistentes."""
  texto = str(valor or "").strip().upper()
  if texto.startswith("TRAYECTO "):
    texto = texto.replace("TRAYECTO ", "", 1).strip()
  return texto


def _registrar_log(db, usuario, accion, detalles):
  """Registra auditoría de cambios en MongoDB."""
  db["logs_auditoria"].insert_one({
      "usuario": usuario,
      "accion": accion,
      "detalles": detalles,
      "fecha": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
  })


def _df_a_excel_bytes(df, nombre_hoja="Estudiantes"):
  """Convierte un DataFrame a bytes de archivo Excel (.xlsx)."""
  buffer = BytesIO()
  with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
    df.to_excel(writer, index=False, sheet_name=nombre_hoja[:31])
  buffer.seek(0)
  return buffer.getvalue()


def _boton_descarga_excel(df, filename_base, label="📥 Descargar Listado en Excel"):
  """Renderiza botón de descarga en .xlsx."""
  try:
    excel_bytes = _df_a_excel_bytes(df, nombre_hoja=filename_base)
    st.download_button(
        label=label,
        data=excel_bytes,
        file_name=f"{filename_base}.xlsx",
        mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        type="primary",
        use_container_width=True,
    )
  except ImportError:
    csv_bytes = df.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        label="📥 Descargar Listado (CSV - falta openpyxl)",
        data=csv_bytes,
        file_name=f"{filename_base}.csv",
        mime="text/csv",
        use_container_width=True,
    )


def _cargar_datos_combinados(db):
  """Cruza inscripciones_historial con estudiantes y carreras usando la cédula."""
  carreras_map = {}
  for c in db["carreras"].find({}, {"_id": 0}):
    cod = str(c.get("cod_pnf", "")).strip()
    nom = str(c.get("nombre_pnf", "")).strip()
    if cod:
      carreras_map[cod] = nom or cod

  estudiantes_map = {}
  for est in db["estudiantes"].find({}, {"_id": 0}):
    ced_key = _norm_cedula(est.get("cedula"))
    if ced_key:
      estudiantes_map[ced_key] = est

  filas = []
  for insc in db["inscripciones_historial"].find({}):
    ced_key = _norm_cedula(insc.get("cedula"))
    if not ced_key:
      continue

    est = estudiantes_map.get(ced_key, {})
    cod_pnf = str(insc.get("cod_pnf", "")).strip()
    trayecto = _norm_trayecto(insc.get("trayecto"))
    estado = str(insc.get("estado", "Activo")).strip() or "Activo"
    seccion = str(insc.get("seccion", "")).strip()

    filas.append({
        "_id_insc": insc.get("_id"),
        "Cédula": ced_key,
        "Apellidos": str(est.get("apellidos", "")).strip().upper(),
        "Nombres": str(est.get("nombres", "")).strip().upper(),
        "Código PNF": cod_pnf,
        "Carrera / PNF": carreras_map.get(cod_pnf, cod_pnf or "Sin Carrera"),
        "Trayecto": trayecto or "N/A",
        "Sección": seccion or "N/A",
        "Estado": estado,
        "ASIC": str(est.get("asic", "")).strip(),
        "Teléfono": str(est.get("tlf", est.get("telefono", ""))).strip(),
        "Correo": str(est.get("correo", est.get("email", ""))).strip(),
    })

  return filas, carreras_map, estudiantes_map


def render():
  st.title("📋 Control de Estudiantes")
  st.caption(
      "Módulo para analistas: consulta de estudiantes activos por carrera y"
      " trayecto, exportación a Excel y gestión de bajas, licencias y traslados."
  )

  if not db_conectada:
    st.error("⚠️ No hay conexión con la base de datos MongoDB.")
    return

  db = get_db()
  inscripciones_col = db["inscripciones_historial"]
  movimientos_col = db["historial_movimientos_estudiantes"]
  usuario_actual = st.session_state.get("username", "Analista")

  filas, carreras_map, _ = _cargar_datos_combinados(db)
  if not filas:
    st.warning("No se encontraron registros en `inscripciones_historial`.")
    return

  df_todos = pd.DataFrame(filas)
  cols_mostrar = [
      "Cédula",
      "Apellidos",
      "Nombres",
      "Carrera / PNF",
      "Trayecto",
      "Sección",
      "Estado",
      "ASIC",
      "Teléfono",
      "Correo",
  ]

  df_activos = df_todos[df_todos["Estado"].str.lower() == "activo"].copy()

  # Pestañas principales del módulo
  tab_carrera, tab_trayecto, tab_bajas, tab_movimientos = st.tabs([
      "🏛️ Activos por Carrera",
      "📚 Activos por Trayecto",
      "🔄 Bajas, Licencias y Traslados",
      "🕘 Historial de Movimientos",
  ])

  # ==========================================================================
  # PESTAÑA 1: ESTUDIANTES ACTIVOS POR CARRERA
  # ==========================================================================
  with tab_carrera:
    st.markdown("### 🏛️ Listado de Estudiantes Activos por Carrera / PNF")

    carreras_disponibles = sorted(
        [c for c in df_activos["Carrera / PNF"].unique() if str(c).strip()]
    )
    opciones_carrera = ["Todas las carreras"] + carreras_disponibles

    col_c1, col_c2 = st.columns([3, 1.5])
    with col_c1:
      carrera_sel = st.selectbox(
          "Seleccionar Carrera / PNF",
          opciones_carrera,
          key="ctrl_est_carrera_sel",
      )
    with col_c2:
      buscar_txt_c = st.text_input(
          "Buscar cédula o nombre",
          placeholder="Ej: 27575632",
          key="ctrl_est_buscar_carrera",
      ).strip()

    df_filtrado_c = df_activos.copy()
    if carrera_sel != "Todas las carreras":
      df_filtrado_c = df_filtrado_c[df_filtrado_c["Carrera / PNF"] == carrera_sel]

    if buscar_txt_c:
      mask = (
          df_filtrado_c["Cédula"].str.contains(buscar_txt_c, case=False, na=False)
          | df_filtrado_c["Apellidos"].str.contains(buscar_txt_c, case=False, na=False)
          | df_filtrado_c["Nombres"].str.contains(buscar_txt_c, case=False, na=False)
      )
      df_filtrado_c = df_filtrado_c[mask]

    df_filtrado_c = df_filtrado_c.sort_values(
        by=["Carrera / PNF", "Trayecto", "Apellidos", "Nombres"]
    )

    st.metric("Total de estudiantes activos", len(df_filtrado_c))
    if not df_filtrado_c.empty:
      st.dataframe(
          df_filtrado_c[cols_mostrar],
          use_container_width=True,
          hide_index=True,
      )
      nombre_arch = (
          "Activos_Todas_Carreras"
          if carrera_sel == "Todas las carreras"
          else f"Activos_{carrera_sel.replace(' ', '_')}"
      )
      _boton_descarga_excel(
          df_filtrado_c[cols_mostrar],
          nombre_arch,
          label="📥 Descargar Activos por Carrera (Excel)",
      )
    else:
      st.info("No hay estudiantes activos que coincidan con el filtro.")

  # ==========================================================================
  # PESTAÑA 2: ESTUDIANTES ACTIVOS POR TRAYECTO
  # ==========================================================================
  with tab_trayecto:
    st.markdown("### 📚 Listado de Estudiantes Activos por Trayecto")

    trayectos_disponibles = sorted(
        [t for t in df_activos["Trayecto"].unique() if str(t).strip()]
    )
    opciones_trayecto = ["Todos los trayectos"] + trayectos_disponibles

    col_t1, col_t2, col_t3 = st.columns([1.4, 2, 1.4])
    with col_t1:
      trayecto_sel = st.selectbox(
          "Trayecto",
          opciones_trayecto,
          key="ctrl_est_trayecto_sel",
      )
    with col_t2:
      carrera_t_sel = st.selectbox(
          "Filtrar por Carrera (Opcional)",
          ["Todas"] + sorted([c for c in df_activos["Carrera / PNF"].unique() if str(c).strip()]),
          key="ctrl_est_trayecto_carrera",
      )
    with col_t3:
      secciones_disp = sorted(
          [s for s in df_activos["Sección"].unique() if str(s).strip()]
      )
      seccion_sel = st.selectbox(
          "Sección (Opcional)",
          ["Todas"] + secciones_disp,
          key="ctrl_est_trayecto_seccion",
      )

    df_filtrado_t = df_activos.copy()
    if trayecto_sel != "Todos los trayectos":
      df_filtrado_t = df_filtrado_t[df_filtrado_t["Trayecto"] == trayecto_sel]
    if carrera_t_sel != "Todas":
      df_filtrado_t = df_filtrado_t[df_filtrado_t["Carrera / PNF"] == carrera_t_sel]
    if seccion_sel != "Todas":
      df_filtrado_t = df_filtrado_t[df_filtrado_t["Sección"] == seccion_sel]

    df_filtrado_t = df_filtrado_t.sort_values(
        by=["Trayecto", "Sección", "Carrera / PNF", "Apellidos", "Nombres"]
    )

    st.metric("Total en el trayecto seleccionado", len(df_filtrado_t))
    if not df_filtrado_t.empty:
      st.dataframe(
          df_filtrado_t[cols_mostrar],
          use_container_width=True,
          hide_index=True,
      )
      nombre_arch_t = (
          "Activos_Todos_Trayectos"
          if trayecto_sel == "Todos los trayectos"
          else f"Activos_Trayecto_{trayecto_sel}"
      )
      _boton_descarga_excel(
          df_filtrado_t[cols_mostrar],
          nombre_arch_t,
          label="📥 Descargar Activos por Trayecto (Excel)",
      )
    else:
      st.info("No hay estudiantes activos para la combinación seleccionada.")

  # ==========================================================================
  # PESTAÑA 3: BAJAS, LICENCIAS Y TRASLADOS
  # ==========================================================================
  with tab_bajas:
    st.markdown("### 🔄 Gestión de Bajas, Licencias y Traslados")
    st.info(
        "Busca al estudiante por su cédula para cambiar su estado (**Activo** ↔"
        " **Pasivo / Baja / Licencia / Traslado**) o realizar un traslado de"
        " carrera, trayecto o sección en `inscripciones_historial`."
    )

    cedula_buscar = st.text_input(
        "Cédula del estudiante (sin puntos ni espacios)",
        placeholder="Ej: 27575632",
        key="ctrl_est_baja_cedula",
    ).strip()

    if cedula_buscar:
      ced_limpia = _norm_cedula(cedula_buscar)
      c_int = int(ced_limpia) if ced_limpia.isdigit() else None
      q_ced = {"$or": [{"cedula": ced_limpia}]}
      if c_int is not None:
        q_ced["$or"].append({"cedula": c_int})

      est_doc = db["estudiantes"].find_one(q_ced)
      insc_docs = list(inscripciones_col.find(q_ced))

      if not insc_docs:
        st.warning("No se encontraron inscripciones para esa cédula.")
      else:
        if est_doc:
          st.success(
              f"**Estudiante:** {est_doc.get('apellidos', '').upper()},"
              f" {est_doc.get('nombres', '').upper()} — **C.I.:**"
              f" {ced_limpia} — **ASIC:** {est_doc.get('asic', 'N/A')}"
          )
        else:
          st.warning(
              f"Cédula **{ced_limpia}** encontrada en `inscripciones_historial`"
              " (sin ficha en `estudiantes`)."
          )

        opciones_insc = {}
        for idx, doc in enumerate(insc_docs):
          cod_p = str(doc.get("cod_pnf", "")).strip()
          nom_p = carreras_map.get(cod_p, cod_p or "Sin Carrera")
          tray_p = _norm_trayecto(doc.get("trayecto")) or "N/A"
          sec_p = str(doc.get("seccion", "N/A")).strip()
          est_p = str(doc.get("estado", "Activo")).strip()
          etiqueta = (
              f"[{idx + 1}] {nom_p} | Trayecto {tray_p} | Sección {sec_p} |"
              f" Estado actual: {est_p}"
          )
          opciones_insc[etiqueta] = doc

        insc_sel_label = st.selectbox(
            "Seleccione el registro de inscripción a modificar",
            list(opciones_insc.keys()),
            key="ctrl_est_sel_insc_doc",
        )
        insc_doc = opciones_insc[insc_sel_label]
        estado_actual = str(insc_doc.get("estado", "Activo")).strip()

        accion_sel = st.radio(
            "Acción a realizar",
            [
                "Baja (Activo → Pasivo)",
                "Licencia Temporal",
                "Traslado (Carrera / Trayecto / Sección)",
                "Reincorporación / Activar (→ Activo)",
            ],
            horizontal=True,
            key="ctrl_est_accion_radio",
        )

        with st.form("form_accion_control_estudiante"):
          nuevo_estado = estado_actual
          nuevo_cod_pnf = str(insc_doc.get("cod_pnf", "")).strip()
          nuevo_trayecto = _norm_trayecto(insc_doc.get("trayecto")) or "I"
          nueva_seccion = str(insc_doc.get("seccion", "1")).strip()

          if accion_sel == "Baja (Activo → Pasivo)":
            nuevo_estado = st.selectbox(
                "Estado resultante",
                ["Pasivo", "Baja", "Retirado"],
                index=0,
            )
          elif accion_sel == "Licencia Temporal":
            nuevo_estado = "Licencia"
            st.caption("El estado del estudiante pasará a **Licencia**.")
          elif accion_sel == "Reincorporación / Activar (→ Activo)":
            nuevo_estado = "Activo"
            st.caption("El estado del estudiante volverá a **Activo**.")
          elif accion_sel == "Traslado (Carrera / Trayecto / Sección)":
            nuevo_estado = st.selectbox(
                "Estado tras el traslado",
                ["Activo", "Traslado"],
                index=0,
            )
            lista_pnf_cod = list(carreras_map.keys())
            if nuevo_cod_pnf and nuevo_cod_pnf not in lista_pnf_cod:
              lista_pnf_cod.insert(0, nuevo_cod_pnf)
            idx_pnf = lista_pnf_cod.index(nuevo_cod_pnf) if nuevo_cod_pnf in lista_pnf_cod else 0
            nuevo_cod_pnf = st.selectbox(
                "Nueva Carrera / PNF",
                lista_pnf_cod,
                index=idx_pnf,
                format_func=lambda k: f"{k} - {carreras_map.get(k, k)}",
            )
            col_tr1, col_tr2 = st.columns(2)
            with col_tr1:
              trayectos_lista = ["I", "II", "III", "IV", "V", "VI"]
              idx_tray = (
                  trayectos_lista.index(nuevo_trayecto)
                  if nuevo_trayecto in trayectos_lista
                  else 0
              )
              nuevo_trayecto = st.selectbox(
                  "Nuevo Trayecto", trayectos_lista, index=idx_tray
              )
            with col_tr2:
              nueva_seccion = st.text_input(
                  "Nueva Sección", value=nueva_seccion
              ).strip()

          observacion = st.text_area(
              "Motivo / Observación (Obligatorio para auditoría)",
              placeholder="Ej: Solicitud escrita de retiro / Licencia médica / Cambio de ASIC o PNF...",
          ).strip()

          btn_aplicar = st.form_submit_button(
              "💾 Aplicar Cambio", type="primary"
          )

          if btn_aplicar:
            if not observacion:
              st.error("Por favor ingrese el motivo u observación del trámite.")
            else:
              update_fields = {
                  "estado": nuevo_estado,
                  "cod_pnf": nuevo_cod_pnf,
                  "trayecto": nuevo_trayecto,
                  "seccion": nueva_seccion,
                  "ultima_actualizacion": datetime.utcnow().strftime(
                      "%Y-%m-%d %H:%M:%S"
                  ),
              }
              inscripciones_col.update_one(
                  {"_id": insc_doc["_id"]},
                  {"$set": update_fields},
              )

              movimientos_col.insert_one({
                  "cedula": ced_limpia,
                  "estudiante": (
                      f"{est_doc.get('apellidos', '')} {est_doc.get('nombres', '')}".strip()
                      if est_doc
                      else ced_limpia
                  ),
                  "accion": accion_sel,
                  "estado_anterior": estado_actual,
                  "estado_nuevo": nuevo_estado,
                  "cod_pnf_anterior": str(insc_doc.get("cod_pnf", "")),
                  "cod_pnf_nuevo": nuevo_cod_pnf,
                  "trayecto_nuevo": nuevo_trayecto,
                  "seccion_nueva": nueva_seccion,
                  "observacion": observacion,
                  "usuario": usuario_actual,
                  "fecha": datetime.utcnow().strftime("%Y-%m-%d %H:%M:%S"),
              })

              _registrar_log(
                  db,
                  usuario_actual,
                  "CONTROL_ESTUDIANTE",
                  f"{accion_sel} | Cédula {ced_limpia} | {estado_actual} -> {nuevo_estado} | PNF: {nuevo_cod_pnf} T:{nuevo_trayecto} S:{nueva_seccion} | Motivo: {observacion}",
              )

              st.success("¡Cambio aplicado y registrado exitosamente!")
              st.rerun()

  # ==========================================================================
  # PESTAÑA 4: HISTORIAL DE MOVIMIENTOS Y EXPORTACIÓN
  # ==========================================================================
  with tab_movimientos:
    st.markdown("### 🕘 Historial de Bajas, Licencias y Traslados")
    movs = list(movimientos_col.find({}, {"_id": 0}).sort("fecha", -1))
    if movs:
      df_movs = pd.DataFrame(movs)
      st.dataframe(df_movs, use_container_width=True, hide_index=True)
      _boton_descarga_excel(
          df_movs,
          "Historial_Movimientos_Estudiantes",
          label="📥 Descargar Historial de Movimientos (Excel)",
      )
    else:
      st.info("Aún no se han registrado bajas, licencias ni traslados.")
