from pathlib import Path
import zipfile
import pandas as pd
import requests

URL = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados/receitas-2025.zip"
PASTA_TRABALHO = Path("dados_tcesp")
PASTA_TRABALHO.mkdir(exist_ok=True)

ZIP_PATH = PASTA_TRABALHO / "receitas-2025.zip"
EXTRACT_DIR = PASTA_TRABALHO / "receitas-2025"


def coletar_e_inspecionar() -> None:
  # 1. Baixa o arquivo ZIP em blocos
  with requests.get(URL, stream=True, timeout=120) as resp:
    resp.raise_for_status()
    with open(ZIP_PATH, "wb") as f:
      for chunk in resp.iter_content(chunk_size=1024 * 1024):
        if chunk:
          f.write(chunk)

  # 2. Extrai o conteúdo do ZIP
  EXTRACT_DIR.mkdir(exist_ok=True)
  with zipfile.ZipFile(ZIP_PATH, "r") as zf:
    zf.extractall(EXTRACT_DIR)
    arquivos_extraidos = zf.namelist()

  print("Arquivos dentro do ZIP:", arquivos_extraidos)

  # 3. Localiza o primeiro CSV e lê uma amostra
  csv_files = sorted(EXTRACT_DIR.rglob("*.csv"))
  if not csv_files:
    print("Nenhum arquivo CSV encontrado após a extração.")
    return

  alvo = csv_files[0]
  df_sample = pd.read_csv(alvo, sep=";", encoding="latin1", nrows=5)
  print("Arquivo inspecionado:", alvo.name)
  print("Colunas encontradas:", list(df_sample.columns))
  print(df_sample.head())


if __name__ == "__main__":
  coletar_e_inspecionar()
