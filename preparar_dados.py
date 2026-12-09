import gc
from pathlib import Path
import unicodedata
import zipfile
import pandas as pd
import requests

BASE_URL = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados"
PASTA_TRABALHO = Path("dados_tcesp")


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


def encontrar_coluna_municipio(df: pd.DataFrame) -> str | None:
  for col in df.columns:
    if "municipio" in col.lower():
      return col
  return None


def escolher_csv(extract_dir: Path, nome_base: str) -> Path | None:
  csv_files = sorted(extract_dir.rglob("*.csv"))
  if not csv_files:
    return None
  prefixo = nome_base.split("-")[0].lower()
  for arq in csv_files:
    nome_lower = arq.name.lower()
    if prefixo in nome_lower and "dicionario" not in nome_lower:
      return arq
  return csv_files[0]


def gerar_parquet_francisco_morato(nome_base: str, nome_arquivo_zip: str) -> None:
  url = f"{BASE_URL}/{nome_arquivo_zip}"
  PASTA_TRABALHO.mkdir(exist_ok=True)
  zip_path = PASTA_TRABALHO / nome_arquivo_zip
  extract_dir = PASTA_TRABALHO / nome_base
  saida_parquet = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"

  print(f"[{nome_base}] Baixando {url} ...")
  with requests.get(url, stream=True, timeout=600) as resp:
    resp.raise_for_status()
    with open(zip_path, "wb") as f:
      for chunk in resp.iter_content(chunk_size=1024 * 1024):
        if chunk:
          f.write(chunk)

  print(f"[{nome_base}] Extraindo ZIP...")
  extract_dir.mkdir(exist_ok=True)
  with zipfile.ZipFile(zip_path, "r") as zf:
    zf.extractall(extract_dir)

  if zip_path.exists():
    zip_path.unlink()

  csv_alvo = escolher_csv(extract_dir, nome_base)
  if not csv_alvo or not csv_alvo.exists():
    print(f"[{nome_base}] Nenhum CSV encontrado.")
    return

  print(f"[{nome_base}] Filtrando Francisco Morato em {csv_alvo.name}...")
  alvo_norm = normalizar_texto("Francisco Morato")
  partes = []
  col_mun = None
  blocos = 0

  for chunk in pd.read_csv(
      csv_alvo, sep=";", encoding="latin1", chunksize=25_000, low_memory=False
  ):
    blocos += 1
    if col_mun is None:
      col_mun = encontrar_coluna_municipio(chunk)

    if col_mun and col_mun in chunk.columns:
      filtrado = chunk.loc[
          chunk[col_mun].map(normalizar_texto) == alvo_norm
      ].copy()
      if not filtrado.empty:
        partes.append(filtrado)

    del chunk
    if blocos % 20 == 0:
      gc.collect()
      print(f"[{nome_base}] {blocos} blocos lidos...")

  df_fm = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
  partes.clear()
  gc.collect()

  if not df_fm.empty:
    df_fm.to_parquet(saida_parquet, index=False)
    print(f"[{nome_base}] Salvo {len(df_fm)} linhas em {saida_parquet}")
  else:
    print(f"[{nome_base}] Nenhum registro encontrado para Francisco Morato.")


if __name__ == "__main__":
  gerar_parquet_francisco_morato("receitas-2025", "receitas-2025.zip")
  gerar_parquet_francisco_morato("despesas-2025", "despesas-2025.zip")
