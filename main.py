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


def carregar_planilha_drive(
    nome_base: str,
    url_csv: str,
    coluna_valor: str,
    usar_cache: bool = True,
    filtro_fase: str | None = None,
) -> tuple[pd.DataFrame, str]:
  PASTA_CACHE.mkdir(exist_ok=True)
  sufixo_fase = f"_{normalizar_texto(filtro_fase).lower()}" if filtro_fase else ""
  cache_path = PASTA_CACHE / f"francisco_morato_{nome_base}{sufixo_fase}.parquet"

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

  if filtro_fase and "tp_despesa" in df.columns:
    fase_norm = normalizar_texto(filtro_fase)
    df = df.loc[df["tp_despesa"].map(normalizar_texto) == fase_norm].copy()

  if not df.empty:
    if coluna_valor in df.columns:
      df["vl_num"] = converter_valor_br(df[coluna_valor])
      df["vl_moeda_fmt"] = df["vl_num"].map(formatar_moeda_brl)
    df.to_parquet(cache_path, index=False)

  gc.collect()
  return df, "Google Drive (Sheets CSV)"


def montar_aba(
    titulo: str,
    nome_base: str,
    url_csv: str,
    coluna_valor: str,
    rotulo_valor: str,
    colunas_contexto: list[tuple[str, str]],
    filtro_fase: str | None = None,
):
  ui.label(titulo).classes("text-h6 font-bold")
  status = ui.label("Carregando dados de Francisco Morato...").classes(
      "text-grey-7"
  )
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  with ui.row():
    btn_atualizar = ui.button("Atualizar do Google Drive")

  async def rodar_carga(usar_cache: bool = True):
    btn_atualizar.disable()
    status.text = f"Buscando {nome_base}..."
    try:
      df, origem = await asyncio.to_thread(
          carregar_planilha_drive,
          nome_base,
          url_csv,
          coluna_valor,
          usar_cache,
          filtro_fase,
      )
    except Exception as exc:
      status.text = (
          f"Erro ao carregar {nome_base}: {type(exc).__name__}: {exc} "
          "(verifique se a planilha no Drive está compartilhada com o link)"
      )
      tabela.rows = []
      btn_atualizar.enable()
      return

    if df.empty:
      fase_txt = f" na fase '{filtro_fase}'" if filtro_fase else ""
      status.text = (
          f"{origem} — Nenhum registro encontrado para Francisco Morato"
          f"{fase_txt}."
      )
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
          "label": rotulo_valor,
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df[campos_dados].fillna("").to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    fase_info = f" | Fase: {filtro_fase}" if filtro_fase else ""
    status.text = (
        f"{origem}{fase_info} | Francisco Morato: {len(df)} registros | "
        f"Total ({rotulo_valor}): {formatar_moeda_brl(total)}"
    )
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
    aba_despesas = ui.tab("Despesas (Empenhado)")

  with ui.tab_panels(abas, value=aba_receitas).classes("w-full"):
    with ui.tab_panel(aba_receitas):
      montar_aba(
          titulo="Receitas — Francisco Morato",
          nome_base="receitas-2026",
          url_csv=URL_CSV_RECEITAS,
          coluna_valor="vl_arrecadacao",
          rotulo_valor="Valor Arrecadado",
          colunas_contexto=[
              ("mes_ref_extenso", "Mês"),
              ("ds_orgao", "Órgão"),
              ("ds_poder", "Poder"),
              ("ds_categoria", "Categoria"),
              ("ds_fonte_recurso", "Fonte de Recurso"),
              ("ds_tipo", "Tipo / Alínea"),
          ],
      )

    with ui.tab_panel(aba_despesas):
      montar_aba(
          titulo="Despesas Empenhadas — Francisco Morato",
          nome_base="despesas-2026",
          url_csv=URL_CSV_DESPESAS,
          coluna_valor="vl_despesa",
          rotulo_valor="Valor Empenhado",
          filtro_fase="Empenhado",
          colunas_contexto=[
              ("mes_ref_extenso", "Mês"),
              ("tp_despesa", "Fase"),
              ("nr_empenho", "Empenho"),
              ("ds_despesa", "Credor / Despesa"),
              ("ds_funcao_governo", "Função"),
              ("ds_modalidade_lic", "Modalidade"),
              ("ds_elemento", "Elemento"),
          ],
      )


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
