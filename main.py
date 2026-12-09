from pathlib import Path
import zipfile
import pandas as pd
import requests

url = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados/receitas-2025.zip"
pasta_trabalho = Path("dados_tcesp")
pasta_trabalho.mkdir(exist_ok=True)

zip_path = pasta_trabalho / "receitas-2025.zip"
extract_dir = pasta_trabalho / "receitas-2025"

# 1. Baixa o arquivo ZIP
with requests.get(url, stream=True, timeout=60) as resp:
  resp.raise_for_status()
  with open(zip_path, "wb") as f:
    for chunk in resp.iter_content(chunk_size=1024 * 1024):
      if chunk:
        f.write(chunk)

# 2. Extrai o conteúdo do ZIP
extract_dir.mkdir(exist_ok=True)
with zipfile.ZipFile(zip_path, "r") as zf:
  zf.extractall(extract_dir)
  arquivos_extraidos = zf.namelist()

print("Arquivos dentro do ZIP:", arquivos_extraidos)

# 3. Localiza o primeiro arquivo de dados (ex.: .csv) e lê uma amostra
csv_files = list(extract_dir.rglob("*.csv"))
if csv_files:
  alvo = csv_files[0]
  # Em bases públicas brasileiras é comum usar ';' e 'latin1' ou 'utf-8'
  df_sample = pd.read_csv(alvo, sep=";", encoding="latin1", nrows=5)
  print("Colunas encontradas:", list(df_sample.columns))
  print(df_sample.head())
