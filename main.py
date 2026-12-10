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
        df_completo.loc[fases_norm.str.contains("EMPENH", na=False), "vl_num"].sum()
    )
    totais["liquidado"] = float(
        df_completo.loc[fases_norm.str.contains("LIQUID", na=False), "vl_num"].sum()
    )
    totais["pago"] = float(
        df_completo.loc[fases_norm.str.contains("PAGO|PAGAM", na=False), "vl_num"].sum()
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


def montar_aba_receitas():
  ui.label("Receitas — Francisco Morato").classes("text-h6 font-bold")
  status = ui.label("Carregando receitas de Francisco Morato...").classes(
      "text-grey-7"
  )
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  with ui.row():
    btn_atualizar = ui.button("Atualizar do Google Drive")

  colunas_contexto = [
      ("mes_ref_extenso", "Mês"),
      ("ds_orgao", "Órgão"),
      ("ds_poder", "Poder"),
      ("ds_categoria", "Categoria"),
      ("ds_fonte_recurso", "Fonte de Recurso"),
      ("ds_tipo", "Tipo / Alínea"),
  ]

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

    if df.empty:
      status.text = f"{origem} — Nenhum registro encontrado para Francisco Morato."
      tabela.rows = []
      btn_atualizar.enable()
      return

    colunas_def = []
    campos_dados = []
    for campo, rotulo in colunas_contexto:
      if campo in df.columns:
        campos_dados.append(campo)
        colunas_def.append({
            "name": campo,
            "label": rotulo,
            "field": campo,
            "align": "left",
        })
    if "vl_moeda_fmt" in df.columns:
      campos_dados.append("vl_moeda_fmt")
      colunas_def.append({
          "name": "vl_moeda_fmt",
          "label": "Valor Arrecadado",
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df[campos_dados].fillna("").to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"{origem} | Francisco Morato: {len(df)} registros | "
        f"Total Arrecadado: {formatar_moeda_brl(total)}"
    )
    btn_atualizar.enable()

  btn_atualizar.on_click(lambda: rodar_carga(usar_cache=False))
  ui.timer(0.15, lambda: rodar_carga(usar_cache=True), once=True)


def montar_aba_despesas():
  ui.label("Despesas — Francisco Morato").classes("text-h6 font-bold")
  status = ui.label("Carregando despesas de Francisco Morato...").classes(
      "text-grey-7"
  )

  with ui.row().classes("w-full gap-4 my-2"):
    lbl_empenhado = ui.label("Empenhado: R$ 0,00").classes("font-bold text-primary")
    lbl_liquidado = ui.label("Liquidado: R$ 0,00").classes("font-bold text-info")
    lbl_pago = ui.label("Pago: R$ 0,00").classes("font-bold text-positive")
    lbl_anulado = ui.label("Anulado: R$ 0,00").classes("font-bold text-negative")

  with ui.row().classes("items-center gap-4"):
    seletor_fase = ui.select(
        options=["Todas as Fases", "Empenhado", "Liquidado", "Pago", "Anulado"],
        value="Empenhado",
        label="Filtrar tabela por fase",
    ).classes("w-56")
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
  ]

  estado = {"df": pd.DataFrame(), "origem": ""}

  def aplicar_filtro_tabela():
    df_full = estado["df"]
    origem = estado["origem"]
    if df_full.empty:
      tabela.rows = []
      return

    fase_escolhida = seletor_fase.value
    if fase_escolhida and fase_escolhida != "Todas as Fases" and "tp_despesa" in df_full.columns:
      fases_norm = df_full["tp_despesa"].map(normalizar_texto)
      chave = normalizar_texto(fase_escolhida)
      if chave == "PAGO":
        df_view = df_full.loc[fases_norm.str.contains("PAGO|PAGAM", na=False)].copy()
      elif chave == "ANULADO":
        df_view = df_full.loc[
            fases_norm.str.contains("ANUL|ESTORN|CANCEL", na=False)
        ].copy()
      else:
        df_view = df_full.loc[
            fases_norm.str.contains(chave[:6], na=False)
        ].copy()
    else:
      df_view = df_full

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

  seletor_fase.on_value_change(lambda _: aplicar_filtro_tabela())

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

    estado["df"] = df
    estado["origem"] = origem

    totais = calcular_fases_despesa(df)
    lbl_empenhado.text = f"Empenhado: {formatar_moeda_brl(totais['empenhado'])}"
    lbl_liquidado.text = f"Liquidado: {formatar_moeda_brl(totais['liquidado'])}"
    lbl_pago.text = f"Pago: {formatar_moeda_brl(totais['pago'])}"
    lbl_anulado.text = f"Anulado: {formatar_moeda_brl(totais['anulado'])}"

    aplicar_filtro_tabela()
    btn_atualizar.enable()

  btn_atualizar.on_click(lambda: rodar_carga(usar_cache=False))
  ui.timer(0.15, lambda: rodar_carga(usar_cache=True), once=True)


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Francisco Morato (2026)").classes(
      "text-h5 font-bold"
  )

  with ui.tabs().classes("w-full") as abas:
    aba_receitas = ui.tab("Receitas")
    aba_despesas = ui.tab("Despesas")

  with ui.tab_panels(abas, value=aba_receitas).classes("w-full"):
    with ui.tab_panel(aba_receitas):
      montar_aba_receitas()

    with ui.tab_panel(aba_despesas):
      montar_aba_despesas()


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
