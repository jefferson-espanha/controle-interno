import asyncio
import gc
import io
import os
from pathlib import Path
import unicodedata
from nicegui import ui
import pandas as pd
import requests

SHEET_ID_RECEITAS = "1DTL1NuKsO5E5crXxEtgCkcQOByXyiKepSO7CX1hwrJE"
SHEET_ID_DESPESAS = "1bcOOr9Us_DEjKmHwogh64otkRi0adV9habsifoUY-NM"

URL_CSV_RECEITAS = (
    f"https://docs.google.com/spreadsheets/d/{SHEET_ID_RECEITAS}/export?format=csv"
)
URL_CSV_DESPESAS = (
    f"https://docs.google.com/spreadsheets/d/{SHEET_ID_DESPESAS}/export?format=csv"
)

REFERENCIA_DESPESA_TCE = 636364323.86
PASTA_CACHE = Path("dados_tcesp")


def normalizar_texto(valor: str) -> str:
  texto = unicodedata.normalize("NFKD", str(valor or ""))
  texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
  return " ".join(texto.upper().split())


def converter_valor_br(serie: pd.Series) -> pd.Series:
  s = (
      serie.astype(str)
      .str.strip()
      .str.replace("R$", "", regex=False)
      .str.strip()
  )
  tem_virgula = s.str.contains(",", regex=False)
  s_br = s.where(
      ~tem_virgula,
      s.str.replace(".", "", regex=False).str.replace(",", ".", regex=False),
  )
  return pd.to_numeric(s_br, errors="coerce").fillna(0.0)


def formatar_moeda_brl(valor: float) -> str:
  numero = float(valor or 0.0)
  sinal = "-" if numero < 0 else ""
  absoluto = abs(numero)
  parte_inteira, parte_decimal = f"{absoluto:,.2f}".split(".")
  inteira_br = parte_inteira.replace(",", ".")
  return f"{sinal}R$ {inteira_br},{parte_decimal}"


def calcular_fases_despesa(df_completo: pd.DataFrame) -> dict[str, float]:
  totais = {
      "empenhado": 0.0,
      "liquidado": 0.0,
      "pago": 0.0,
      "anulado": 0.0,
  }
  if df_completo.empty or "vl_num" not in df_completo.columns:
    return totais

  if "tp_despesa" in df_completo.columns:
    fases_norm = df_completo["tp_despesa"].map(normalizar_texto)
    totais["empenhado"] = float(
        df_completo.loc[
            fases_norm.str.contains("EMPENH", na=False), "vl_num"
        ].sum()
    )
    totais["liquidado"] = float(
        df_completo.loc[
            fases_norm.str.contains("LIQUID", na=False), "vl_num"
        ].sum()
    )
    totais["pago"] = float(
        df_completo.loc[
            fases_norm.str.contains("PAGO|PAGAM", na=False), "vl_num"
        ].sum()
    )
    totais["anulado"] = float(
        df_completo.loc[
            fases_norm.str.contains("ANUL|ESTORN|CANCEL", na=False), "vl_num"
        ].sum()
    )

  return totais


def carregar_planilha_drive(
    nome_base: str,
    url_csv: str,
    coluna_valor: str,
    usar_cache: bool = True,
) -> tuple[pd.DataFrame, str]:
  PASTA_CACHE.mkdir(exist_ok=True)
  cache_path = PASTA_CACHE / f"francisco_morato_{nome_base}_completo.parquet"

  if usar_cache and cache_path.exists():
    df_cache = pd.read_parquet(cache_path)
    if coluna_valor in df_cache.columns:
      df_cache["vl_num"] = converter_valor_br(df_cache[coluna_valor])
      df_cache["vl_moeda_fmt"] = df_cache["vl_num"].map(formatar_moeda_brl)
    return df_cache, f"Cache local ({cache_path.name})"

  resp = requests.get(url_csv, timeout=120)
  resp.raise_for_status()

  texto_csv = resp.content.decode("utf-8-sig", errors="replace")
  df = pd.read_csv(io.StringIO(texto_csv), dtype=str, low_memory=False)

  if "ds_municipio" in df.columns:
    alvo_norm = normalizar_texto("Francisco Morato")
    df = df.loc[df["ds_municipio"].map(normalizar_texto) == alvo_norm].copy()

  if not df.empty:
    if coluna_valor in df.columns:
      df["vl_num"] = converter_valor_br(df[coluna_valor])
      df["vl_moeda_fmt"] = df["vl_num"].map(formatar_moeda_brl)
    df.to_parquet(cache_path, index=False)

  gc.collect()
  return df, "Google Drive (Sheets CSV)"


def construir_resumo_mensal(
    df_rec: pd.DataFrame, df_desp: pd.DataFrame
) -> list[dict]:
  meses_map: dict[int, dict] = {}

  def garantir_mes(mes_num: int, rotulo: str) -> dict:
    if mes_num not in meses_map:
      meses_map[mes_num] = {
          "mes_num": mes_num,
          "mes": rotulo or f"Mês {mes_num}",
          "receita_num": 0.0,
          "empenhado_num": 0.0,
          "liquidado_num": 0.0,
          "pago_num": 0.0,
          "anulado_num": 0.0,
      }
    return meses_map[mes_num]

  if not df_rec.empty and "vl_num" in df_rec.columns:
    for _, row in df_rec.iterrows():
      try:
        m = int(float(str(row.get("mes_referencia", "0")).replace(",", ".")))
      except ValueError:
        m = 0
      rot = str(row.get("mes_ref_extenso", "") or f"Mês {m}")
      garantir_mes(m, rot)["receita_num"] += float(row["vl_num"] or 0.0)

  if not df_desp.empty and "vl_num" in df_desp.columns:
    for _, row in df_desp.iterrows():
      try:
        m = int(float(str(row.get("mes_referencia", "0")).replace(",", ".")))
      except ValueError:
        m = 0
      rot = str(row.get("mes_ref_extenso", "") or f"Mês {m}")
      item = garantir_mes(m, rot)
      fase = normalizar_texto(row.get("tp_despesa", ""))
      val = float(row["vl_num"] or 0.0)
      if "EMPENH" in fase:
        item["empenhado_num"] += val
      elif "LIQUID" in fase:
        item["liquidado_num"] += val
      elif "PAGO" in fase or "PAGAM" in fase:
        item["pago_num"] += val
      elif "ANUL" in fase or "ESTORN" in fase or "CANCEL" in fase:
        item["anulado_num"] += val

  linhas = []
  for m in sorted(meses_map.keys()):
    d = meses_map[m]
    saldo = d["receita_num"] - d["pago_num"]
    linhas.append({
        "mes": d["mes"],
        "receita_fmt": formatar_moeda_brl(d["receita_num"]),
        "empenhado_fmt": formatar_moeda_brl(d["empenhado_num"]),
        "liquidado_fmt": formatar_moeda_brl(d["liquidado_num"]),
        "pago_fmt": formatar_moeda_brl(d["pago_num"]),
        "anulado_fmt": formatar_moeda_brl(d["anulado_num"]),
        "saldo_fmt": formatar_moeda_brl(saldo),
    })
  return linhas


def montar_aba_receitas(estado_global: dict):
  ui.label("Receitas — Francisco Morato").classes("text-h6 font-bold")
  status = ui.label("Carregando receitas de Francisco Morato...").classes(
      "text-grey-7"
  )
  lbl_negativos = ui.label("Estornos / Receitas Negativas: 0").classes(
      "font-bold text-negative"
  )

  with ui.row().classes("items-center gap-4 my-2"):
    busca_rec = ui.input(
        label="Buscar (órgão, categoria, fonte, tipo)",
        placeholder="Ex.: ISSQN, FPM, Saúde...",
    ).classes("w-72")
    apenas_negativos = ui.checkbox("Apenas valores negativos / estornos")
    btn_atualizar = ui.button("Atualizar do Google Drive")

  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  colunas_contexto = [
      ("mes_ref_extenso", "Mês"),
      ("ds_orgao", "Órgão"),
      ("ds_poder", "Poder"),
      ("ds_categoria", "Categoria"),
      ("ds_fonte_recurso", "Fonte de Recurso"),
      ("ds_tipo", "Tipo / Alínea"),
  ]

  def aplicar_filtros_rec():
    df_full = estado_global["df_rec"]
    origem = estado_global["origem_rec"]
    if df_full.empty:
      tabela.rows = []
      return

    df_view = df_full.copy()
    if apenas_negativos.value and "vl_num" in df_view.columns:
      df_view = df_view.loc[df_view["vl_num"] < 0]

    termo = normalizar_texto(busca_rec.value)
    if termo:
      cols_busca = [
          c
          for c in [
              "mes_ref_extenso",
              "ds_orgao",
              "ds_poder",
              "ds_categoria",
              "ds_fonte_recurso",
              "ds_tipo",
          ]
          if c in df_view.columns
      ]
      if cols_busca:
        mascara = pd.Series(False, index=df_view.index)
        for c in cols_busca:
          mascara = mascara | df_view[c].fillna("").map(
              normalizar_texto
          ).str.contains(termo, regex=False)
        df_view = df_view.loc[mascara]

    colunas_def = []
    campos_dados = []
    for campo, rotulo in colunas_contexto:
      if campo in df_view.columns:
        campos_dados.append(campo)
        colunas_def.append({
            "name": campo,
            "label": rotulo,
            "field": campo,
            "align": "left",
        })
    if "vl_moeda_fmt" in df_view.columns:
      campos_dados.append("vl_moeda_fmt")
      colunas_def.append({
          "name": "vl_moeda_fmt",
          "label": "Valor Arrecadado",
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df_view[campos_dados].fillna("").to_dict(orient="records")
    total = df_view["vl_num"].sum() if "vl_num" in df_view.columns else 0.0
    status.text = (
        f"{origem} | Exibindo {len(df_view)} de {len(df_full)} registros | "
        f"Total Arrecadado: {formatar_moeda_brl(total)}"
    )

  busca_rec.on_value_change(lambda _: aplicar_filtros_rec())
  apenas_negativos.on_value_change(lambda _: aplicar_filtros_rec())

  async def rodar_carga(usar_cache: bool = True):
    btn_atualizar.disable()
    status.text = "Buscando receitas..."
    try:
      df, origem = await asyncio.to_thread(
          carregar_planilha_drive,
          "receitas-2026",
          URL_CSV_RECEITAS,
          "vl_arrecadacao",
          usar_cache,
      )
    except Exception as exc:
      status.text = f"Erro ao carregar receitas: {type(exc).__name__}: {exc}"
      tabela.rows = []
      btn_atualizar.enable()
      return

    estado_global["df_rec"] = df
    estado_global["origem_rec"] = origem

    if not df.empty and "vl_num" in df.columns:
      neg_df = df.loc[df["vl_num"] < 0]
      lbl_negativos.text = (
          f"Estornos / Receitas Negativas: {len(neg_df)} registros "
          f"({formatar_moeda_brl(float(neg_df['vl_num'].sum()))})"
      )

    aplicar_filtros_rec()
    if estado_global.get("refresh_mensal"):
      estado_global["refresh_mensal"]()
    btn_atualizar.enable()

  btn_atualizar.on_click(lambda: rodar_carga(usar_cache=False))
  ui.timer(0.15, lambda: rodar_carga(usar_cache=True), once=True)


def montar_aba_despesas(estado_global: dict):
  ui.label("Despesas — Francisco Morato").classes("text-h6 font-bold")
  status = ui.label("Carregando despesas de Francisco Morato...").classes(
      "text-grey-7"
  )

  with ui.row().classes("w-full gap-4 my-2"):
    lbl_empenhado = ui.label("Empenhado: R$ 0,00").classes(
        "font-bold text-primary"
    )
    lbl_liquidado = ui.label("Liquidado: R$ 0,00").classes("font-bold text-info")
    lbl_pago = ui.label("Pago: R$ 0,00").classes("font-bold text-positive")
    lbl_anulado = ui.label("Anulado: R$ 0,00").classes(
        "font-bold text-negative"
    )

  lbl_reconciliacao = ui.label(
      f"Referência TCE-SP: {formatar_moeda_brl(REFERENCIA_DESPESA_TCE)} | "
      "Diferença vs. Empenhado: R$ 0,00"
  ).classes("text-caption text-grey-8")

  with ui.row().classes("items-center gap-4 my-2"):
    seletor_fase = ui.select(
        options=[
            "Todas as Fases",
            "Empenhado",
            "Liquidado",
            "Pago",
            "Anulado",
        ],
        value="Empenhado",
        label="Fase",
    ).classes("w-48")
    busca_desp = ui.input(
        label="Buscar (credor, histórico, modalidade, elemento, função)",
        placeholder="Ex.: DISPENSA, LOCAÇÃO, UNIFORME...",
    ).classes("w-80")
    btn_atualizar = ui.button("Atualizar do Google Drive")

  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  colunas_contexto = [
      ("mes_ref_extenso", "Mês"),
      ("tp_despesa", "Fase"),
      ("nr_empenho", "Empenho"),
      ("ds_despesa", "Credor / Despesa"),
      ("ds_funcao_governo", "Função"),
      ("ds_modalidade_lic", "Modalidade"),
      ("ds_elemento", "Elemento"),
      ("historico_despesa", "Histórico"),
  ]

  def aplicar_filtros_desp():
    df_full = estado_global["df_desp"]
    origem = estado_global["origem_desp"]
    if df_full.empty:
      tabela.rows = []
      return

    fase_escolhida = seletor_fase.value
    if (
        fase_escolhida
        and fase_escolhida != "Todas as Fases"
        and "tp_despesa" in df_full.columns
    ):
      fases_norm = df_full["tp_despesa"].map(normalizar_texto)
      chave = normalizar_texto(fase_escolhida)
      if chave == "PAGO":
        df_view = df_full.loc[
            fases_norm.str.contains("PAGO|PAGAM", na=False)
        ].copy()
      elif chave == "ANULADO":
        df_view = df_full.loc[
            fases_norm.str.contains("ANUL|ESTORN|CANCEL", na=False)
        ].copy()
      else:
        df_view = df_full.loc[
            fases_norm.str.contains(chave[:6], na=False)
        ].copy()
    else:
      df_view = df_full.copy()

    termo = normalizar_texto(busca_desp.value)
    if termo:
      cols_busca = [
          c
          for c in [
              "mes_ref_extenso",
              "tp_despesa",
              "nr_empenho",
              "ds_despesa",
              "ds_funcao_governo",
              "ds_modalidade_lic",
              "ds_elemento",
              "historico_despesa",
          ]
          if c in df_view.columns
      ]
      if cols_busca:
        mascara = pd.Series(False, index=df_view.index)
        for c in cols_busca:
          mascara = mascara | df_view[c].fillna("").map(
              normalizar_texto
          ).str.contains(termo, regex=False)
        df_view = df_view.loc[mascara]

    colunas_def = []
    campos_dados = []
    for campo, rotulo in colunas_contexto:
      if campo in df_view.columns:
        campos_dados.append(campo)
        colunas_def.append({
            "name": campo,
            "label": rotulo,
            "field": campo,
            "align": "left",
        })
    if "vl_moeda_fmt" in df_view.columns:
      campos_dados.append("vl_moeda_fmt")
      colunas_def.append({
          "name": "vl_moeda_fmt",
          "label": "Valor",
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df_view[campos_dados].fillna("").to_dict(orient="records")
    subtotal = df_view["vl_num"].sum() if "vl_num" in df_view.columns else 0.0
    status.text = (
        f"{origem} | Exibindo {len(df_view)} de {len(df_full)} registros "
        f"({fase_escolhida}) | Subtotal exibido: {formatar_moeda_brl(subtotal)}"
    )

  seletor_fase.on_value_change(lambda _: aplicar_filtros_desp())
  busca_desp.on_value_change(lambda _: aplicar_filtros_desp())

  async def rodar_carga(usar_cache: bool = True):
    btn_atualizar.disable()
    status.text = "Buscando despesas de Francisco Morato..."
    try:
      df, origem = await asyncio.to_thread(
          carregar_planilha_drive,
          "despesas-2026",
          URL_CSV_DESPESAS,
          "vl_despesa",
          usar_cache,
      )
    except Exception as exc:
      status.text = f"Erro ao carregar despesas: {type(exc).__name__}: {exc}"
      tabela.rows = []
      btn_atualizar.enable()
      return

    estado_global["df_desp"] = df
    estado_global["origem_desp"] = origem

    totais = calcular_fases_despesa(df)
    lbl_empenhado.text = (
        f"Empenhado: {formatar_moeda_brl(totais['empenhado'])}"
    )
    lbl_liquidado.text = (
        f"Liquidado: {formatar_moeda_brl(totais['liquidado'])}"
    )
    lbl_pago.text = f"Pago: {formatar_moeda_brl(totais['pago'])}"
    lbl_anulado.text = f"Anulado: {formatar_moeda_brl(totais['anulado'])}"

    diff_tce = totais["empenhado"] - REFERENCIA_DESPESA_TCE
    lbl_reconciliacao.text = (
        f"Referência TCE-SP: {formatar_moeda_brl(REFERENCIA_DESPESA_TCE)} | "
        f"Diferença (Empenhado - TCE): {formatar_moeda_brl(diff_tce)}"
    )

    aplicar_filtros_desp()
    if estado_global.get("refresh_mensal"):
      estado_global["refresh_mensal"]()
    if estado_global.get("refresh_alertas"):
      estado_global["refresh_alertas"]()
    btn_atualizar.enable()

  btn_atualizar.on_click(lambda: rodar_carga(usar_cache=False))
  ui.timer(0.25, lambda: rodar_carga(usar_cache=True), once=True)


def montar_aba_mensal(estado_global: dict):
  ui.label("Comparativo Mensal — Receitas x Despesas").classes(
      "text-h6 font-bold"
  )
  colunas_mensal = [
      {"name": "mes", "label": "Mês", "field": "mes", "align": "left"},
      {
          "name": "receita_fmt",
          "label": "Arrecadado",
          "field": "receita_fmt",
          "align": "right",
      },
      {
          "name": "empenhado_fmt",
          "label": "Empenhado",
          "field": "empenhado_fmt",
          "align": "right",
      },
      {
          "name": "liquidado_fmt",
          "label": "Liquidado",
          "field": "liquidado_fmt",
          "align": "right",
      },
      {
          "name": "pago_fmt",
          "label": "Pago",
          "field": "pago_fmt",
          "align": "right",
      },
      {
          "name": "anulado_fmt",
          "label": "Anulado",
          "field": "anulado_fmt",
          "align": "right",
      },
      {
          "name": "saldo_fmt",
          "label": "Saldo (Arrecadado - Pago)",
          "field": "saldo_fmt",
          "align": "right",
      },
  ]
  tabela_mensal = ui.table(
      columns=colunas_mensal, rows=[], pagination={"rowsPerPage": 12}
  ).classes("w-full")

  def atualizar_mensal():
    tabela_mensal.rows = construir_resumo_mensal(
        estado_global.get("df_rec", pd.DataFrame()),
        estado_global.get("df_desp", pd.DataFrame()),
    )

  estado_global["refresh_mensal"] = atualizar_mensal
  ui.timer(0.35, atualizar_mensal, once=True)


def montar_aba_alertas(estado_global: dict):
  ui.label("Alertas e Concentração — Controle Interno").classes(
      "text-h6 font-bold"
  )

  ui.label("1. Contratações Diretas (Dispensa / Inexigível) — Maiores Valores").classes(
      "text-subtitle1 font-bold mt-2"
  )
  tab_diretas = ui.table(
      columns=[
          {"name": "mes", "label": "Mês", "field": "mes", "align": "left"},
          {
              "name": "credor",
              "label": "Credor",
              "field": "credor",
              "align": "left",
          },
          {
              "name": "modalidade",
              "label": "Modalidade",
              "field": "modalidade",
              "align": "left",
          },
          {
              "name": "valor_fmt",
              "label": "Valor",
              "field": "valor_fmt",
              "align": "right",
          },
      ],
      rows=[],
      pagination={"rowsPerPage": 10},
  ).classes("w-full")

  ui.label("2. Top 10 Credores por Valor").classes(
      "text-subtitle1 font-bold mt-4"
  )
  tab_credores = ui.table(
      columns=[
          {
              "name": "credor",
              "label": "Credor",
              "field": "credor",
              "align": "left",
          },
          {
              "name": "valor_fmt",
              "label": "Total",
              "field": "valor_fmt",
              "align": "right",
          },
      ],
      rows=[],
      pagination={"rowsPerPage": 10},
  ).classes("w-full")

  ui.label("3. Execução por Função de Governo").classes(
      "text-subtitle1 font-bold mt-4"
  )
  tab_funcoes = ui.table(
      columns=[
          {
              "name": "funcao",
              "label": "Função",
              "field": "funcao",
              "align": "left",
          },
          {
              "name": "valor_fmt",
              "label": "Total",
              "field": "valor_fmt",
              "align": "right",
          },
      ],
      rows=[],
      pagination={"rowsPerPage": 10},
  ).classes("w-full")

  def atualizar_alertas():
    df_desp = estado_global.get("df_desp", pd.DataFrame())
    if df_desp.empty or "vl_num" not in df_desp.columns:
      return

    if "ds_modalidade_lic" in df_desp.columns:
      mod_norm = df_desp["ds_modalidade_lic"].fillna("").map(normalizar_texto)
      diretas = df_desp.loc[
          mod_norm.str.contains("DISPENSA|INEXIGIVEL", na=False)
      ].sort_values("vl_num", ascending=False).head(15)
      tab_diretas.rows = [
          {
              "mes": str(r.get("mes_ref_extenso", "")),
              "credor": str(r.get("ds_despesa", "")),
              "modalidade": str(r.get("ds_modalidade_lic", "")),
              "valor_fmt": formatar_moeda_brl(float(r["vl_num"])),
          }
          for _, r in diretas.iterrows()
      ]

    if "ds_despesa" in df_desp.columns:
      top_cred = (
          df_desp.groupby("ds_despesa", dropna=False)["vl_num"]
          .sum()
          .sort_values(ascending=False)
          .head(10)
      )
      tab_credores.rows = [
          {"credor": str(k or "Não informado"), "valor_fmt": formatar_moeda_brl(float(v))}
          for k, v in top_cred.items()
      ]

    if "ds_funcao_governo" in df_desp.columns:
      top_func = (
          df_desp.groupby("ds_funcao_governo", dropna=False)["vl_num"]
          .sum()
          .sort_values(ascending=False)
      )
      tab_funcoes.rows = [
          {"funcao": str(k or "Não informada"), "valor_fmt": formatar_moeda_brl(float(v))}
          for k, v in top_func.items()
      ]

  estado_global["refresh_alertas"] = atualizar_alertas
  ui.timer(0.4, atualizar_alertas, once=True)


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Francisco Morato (2026)").classes(
      "text-h5 font-bold"
  )
  estado_global: dict = {}

  with ui.tabs().classes("w-full") as abas:
    aba_receitas = ui.tab("Receitas")
    aba_despesas = ui.tab("Despesas")
    aba_mensal = ui.tab("Mensal (Rec x Desp)")
    aba_alertas = ui.tab("Alertas e Concentração")

  with ui.tab_panels(abas, value=aba_receitas).classes("w-full"):
    with ui.tab_panel(aba_receitas):
      montar_aba_receitas(estado_global)

    with ui.tab_panel(aba_despesas):
      montar_aba_despesas(estado_global)

    with ui.tab_panel(aba_mensal):
      montar_aba_mensal(estado_global)

    with ui.tab_panel(aba_alertas):
      montar_aba_alertas(estado_global)


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
