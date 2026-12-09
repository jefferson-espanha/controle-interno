import os
from pathlib import Path
import unicodedata
import zipfile
from nicegui import ui
import pandas as pd
import requests

URL = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados/receitas-2025.zip"
PASTA_TRABALHO = Path("dados_tcesp")
ZIP_PATH = PASTA_TRABALHO / "receitas-2025.zip"
EXTRACT_DIR = PASTA_TRABALHO / "receitas-2025"
CACHE_FM = PASTA_TRABALHO / "francisco_morato_2025.parquet"


def normalizar_texto(valor: str) -> str:
  texto = unicodedata.normalize("NFKD", str(valor or ""))
  texto = "".join(ch for ch in texto if not unicodedata.combining(ch))
  return " ".join(texto.upper().split())


def converter_valor_br(serie: pd.Series) -> pd.Series:
  limpo = (
      serie.astype(str)
      .str.strip()
      .str.replace(".", "", regex=False)
      .str.replace(",", ".", regex=False)
  )
  return pd.to_numeric(limpo, errors="coerce").fillna(0.0)


def formatar_moeda_brl(valor: float) -> str:
  numero = float(valor or 0.0)
  sinal = "-" if numero < 0 else ""
  absoluto = abs(numero)
  parte_inteira, parte_decimal = f"{absoluto:,.2f}".split(".")
  inteira_br = parte_inteira.replace(",", ".")
  return f"{sinal}R$ {inteira_br},{parte_decimal}"


def baixar_e_extrair() -> Path | None:
  PASTA_TRABALHO.mkdir(exist_ok=True)
  EXTRACT_DIR.mkdir(exist_ok=True)

  with requests.get(URL, stream=True, timeout=120) as resp:
    resp.raise_for_status()
    with open(ZIP_PATH, "wb") as f:
      for chunk in resp.iter_content(chunk_size=1024 * 1024):
        if chunk:
          f.write(chunk)

  with zipfile.ZipFile(ZIP_PATH, "r") as zf:
    zf.extractall(EXTRACT_DIR)

  csv_files = sorted(EXTRACT_DIR.rglob("*.csv"))
  return csv_files[0] if csv_files else None


def carregar_francisco_morato(forcar_reprocessar: bool = False) -> pd.DataFrame:
  if CACHE_FM.exists() and not forcar_reprocessar:
    df_cache = pd.read_parquet(CACHE_FM)
    if "vl_num" not in df_cache.columns and "vl_arrecadacao" in df_cache.columns:
      df_cache["vl_num"] = converter_valor_br(df_cache["vl_arrecadacao"])
    if "vl_num" in df_cache.columns:
      df_cache["vl_arrecadacao_fmt"] = df_cache["vl_num"].map(
          formatar_moeda_brl
      )
    return df_cache

  csv_files = sorted(EXTRACT_DIR.rglob("*.csv"))
  alvo = csv_files[0] if csv_files else baixar_e_extrair()
  if not alvo or not alvo.exists():
    return pd.DataFrame()

  alvo_norm = normalizar_texto("Francisco Morato")
  partes = []

  for chunk in pd.read_csv(
      alvo, sep=";", encoding="latin1", chunksize=100_000, low_memory=False
  ):
    if "ds_municipio" not in chunk.columns:
      continue
    filtrado = chunk.loc[
        chunk["ds_municipio"].map(normalizar_texto) == alvo_norm
    ].copy()
    if not filtrado.empty:
      if "vl_arrecadacao" in filtrado.columns:
        filtrado["vl_num"] = converter_valor_br(filtrado["vl_arrecadacao"])
        filtrado["vl_arrecadacao_fmt"] = filtrado["vl_num"].map(
            formatar_moeda_brl
        )
      partes.append(filtrado)

  df_fm = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
  if not df_fm.empty:
    df_fm.to_parquet(CACHE_FM, index=False)
  return df_fm


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Francisco Morato (Receitas 2025)").classes(
      "text-h5 font-bold"
  )
  status = ui.label("Carregando dados de Francisco Morato...").classes(
      "text-grey-7"
  )
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  def atualizar_tabela(reprocessar: bool = False):
    status.text = "Carregando todos os registros de Francisco Morato..."
    df = carregar_francisco_morato(forcar_reprocessar=reprocessar)
    if df.empty:
      status.text = "Nenhum registro encontrado para Francisco Morato."
      tabela.rows = []
      return

    colunas_def = []
    campos_dados = []

    for campo, rotulo in [
        ("ds_municipio", "Município"),
        ("ds_orgao", "Órgão"),
        ("mes_referencia", "Mês"),
        ("ds_categoria", "Categoria"),
        ("ds_fonte_recurso", "Fonte de Recurso"),
        ("vl_arrecadacao_fmt", "Valor Arrecadado"),
    ]:
      if campo in df.columns:
        campos_dados.append(campo)
        colunas_def.append({
            "name": campo,
            "label": rotulo,
            "field": campo,
            "align": "right" if campo == "vl_arrecadacao_fmt" else "left",
        })

    tabela.columns = colunas_def
    tabela.rows = df[campos_dados].to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"Francisco Morato: {len(df)} registros carregados | Total arrecadado:"
        f" {formatar_moeda_brl(total)}"
    )

  with ui.row():
    ui.button("Recarregar cache", on_click=lambda: atualizar_tabela(False))
    ui.button(
        "Baixar ZIP e refiltrar",
        on_click=lambda: (baixar_e_extrair(), atualizar_tabela(True)),
    )

  atualizar_tabela(False)


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
