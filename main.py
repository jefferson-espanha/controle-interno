import os
from pathlib import Path
import zipfile
from nicegui import ui
import pandas as pd
import requests

URL = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados/receitas-2025.zip"
PASTA_TRABALHO = Path("dados_tcesp")
ZIP_PATH = PASTA_TRABALHO / "receitas-2025.zip"
EXTRACT_DIR = PASTA_TRABALHO / "receitas-2025"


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


def carregar_receitas(limite: int = 200) -> pd.DataFrame:
  csv_files = sorted(EXTRACT_DIR.rglob("*.csv"))
  alvo = csv_files[0] if csv_files else baixar_e_extrair()
  if not alvo or not alvo.exists():
    return pd.DataFrame()

  df = pd.read_csv(alvo, sep=";", encoding="latin1", nrows=limite)
  if "vl_arrecadacao" in df.columns:
    df["vl_num"] = (
        df["vl_arrecadacao"]
        .astype(str)
        .str.replace(".", "", regex=False)
        .str.replace(",", ".", regex=False)
        .astype(float)
    )
  return df


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Receitas TCE-SP (2025)").classes(
      "text-h5 font-bold"
  )
  status = ui.label("Pronto para carregar os dados.").classes(
      "text-grey-7"
  )
  tabela = ui.table(columns=[], rows=[]).classes("w-full")

  def atualizar_tabela():
    status.text = "Carregando dados..."
    df = carregar_receitas(limite=100)
    if df.empty:
      status.text = "Não foi possível carregar o CSV."
      return

    colunas_exibir = [
        c
        for c in [
            "ds_municipio",
            "ds_orgao",
            "mes_referencia",
            "ds_categoria",
            "vl_arrecadacao",
        ]
        if c in df.columns
    ]
    tabela.columns = [
        {"name": c, "label": c, "field": c} for c in colunas_exibir
    ]
    tabela.rows = df[colunas_exibir].to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"Exibindo {len(df)} linhas | Soma da amostra: R$ {total:,.2f}"
    )

  with ui.row():
    ui.button("Atualizar tabela", on_click=atualizar_tabela)
    ui.button(
        "Baixar/extrair ZIP novamente",
        on_click=lambda: (baixar_e_extrair(), atualizar_tabela()),
    )

  atualizar_tabela()


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
