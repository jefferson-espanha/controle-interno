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
    return pd.read_parquet(CACHE_FM)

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
        filtrado["vl_num"] = (
            filtrado["vl_arrecadacao"]
            .astype(str)
            .str.replace(".", "", regex=False)
            .str.replace(",", ".", regex=False)
            .astype(float)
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
  tabela = ui.table(columns=[], rows=[]).classes("w-full")

  def atualizar_tabela(reprocessar: bool = False):
    status.text = "Filtrando registros de Francisco Morato..."
    df = carregar_francisco_morato(forcar_reprocessar=reprocessar)
    if df.empty:
      status.text = "Nenhum registro encontrado para Francisco Morato."
      tabela.rows = []
      return

    colunas_exibir = [
        c
        for c in [
            "ds_municipio",
            "ds_orgao",
            "mes_referencia",
            "ds_categoria",
            "ds_fonte_recurso",
            "vl_arrecadacao",
        ]
        if c in df.columns
    ]
    tabela.columns = [
        {"name": c, "label": c, "field": c} for c in colunas_exibir
    ]
    tabela.rows = df[colunas_exibir].head(200).to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"Francisco Morato: {len(df)} registros | Total arrecadado: R$"
        f" {total:,.2f} (exibindo até 200 linhas)"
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
