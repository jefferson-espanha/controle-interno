import asyncio
import gc
import os
from pathlib import Path
import unicodedata
import zipfile
from nicegui import ui
import pandas as pd
import requests

BASE_URL = "https://transparencia.tce.sp.gov.br/sites/default/files/conjunto-dados"
URL_RECEITAS = f"{BASE_URL}/receitas-2025.zip"
URL_DESPESAS = f"{BASE_URL}/despesas-2025.zip"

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


def formatar_moeda_brl(valor: float) -> str:
  numero = float(valor or 0.0)
  sinal = "-" if numero < 0 else ""
  absoluto = abs(numero)
  parte_inteira, parte_decimal = f"{absoluto:,.2f}".split(".")
  inteira_br = parte_inteira.replace(",", ".")
  return f"{sinal}R$ {inteira_br},{parte_decimal}"


def encontrar_coluna_valor(
    df: pd.DataFrame, preferenciais: list[str]
) -> str | None:
  for col in preferenciais:
    if col in df.columns:
      return col
  for col in df.columns:
    if col.lower().startswith("vl_"):
      return col
  return None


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


def baixar_e_extrair(url: str, nome_base: str) -> Path | None:
  PASTA_TRABALHO.mkdir(exist_ok=True)
  zip_path = PASTA_TRABALHO / f"{nome_base}.zip"
  extract_dir = PASTA_TRABALHO / nome_base
  extract_dir.mkdir(exist_ok=True)

  with requests.get(url, stream=True, timeout=300) as resp:
    resp.raise_for_status()
    with open(zip_path, "wb") as f:
      for chunk in resp.iter_content(chunk_size=1024 * 1024):
        if chunk:
          f.write(chunk)

  with zipfile.ZipFile(zip_path, "r") as zf:
    zf.extractall(extract_dir)

  if zip_path.exists():
    zip_path.unlink()

  return escolher_csv(extract_dir, nome_base)


def processar_francisco_morato(
    url: str,
    nome_base: str,
    colunas_valor_preferenciais: list[str],
    baixar_se_ausente: bool = True,
    forcar_reprocessar: bool = False,
) -> tuple[pd.DataFrame, str | None, str]:
  extract_dir = PASTA_TRABALHO / nome_base
  cache_path = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"

  if cache_path.exists() and not forcar_reprocessar:
    try:
      df_cache = pd.read_parquet(cache_path)
      if not df_cache.empty:
        col_val = encontrar_coluna_valor(df_cache, colunas_valor_preferenciais)
        if col_val:
          df_cache["vl_num"] = converter_valor_br(df_cache[col_val])
          df_cache["vl_moeda_fmt"] = df_cache["vl_num"].map(formatar_moeda_brl)
        return df_cache, col_val, f"Cache ({cache_path.name})"
    except Exception:
      # Se o cache estiver corrompido, segue para reprocessar
      pass

  alvo = escolher_csv(extract_dir, nome_base) if extract_dir.exists() else None
  if (not alvo or not alvo.exists()) and baixar_se_ausente:
    alvo = baixar_e_extrair(url, nome_base)

  if not alvo or not alvo.exists():
    return (
        pd.DataFrame(),
        None,
        "Ainda não baixado. Clique em 'Baixar e Filtrar'.",
    )

  alvo_norm = normalizar_texto("Francisco Morato")
  partes = []
  col_val_detectada = None
  col_mun_detectada = None

  for chunk in pd.read_csv(
      alvo, sep=";", encoding="latin1", chunksize=50_000, low_memory=False
  ):
    if col_mun_detectada is None:
      col_mun_detectada = encontrar_coluna_municipio(chunk)

    if not col_mun_detectada or col_mun_detectada not in chunk.columns:
      del chunk
      gc.collect()
      continue

    if col_val_detectada is None:
      col_val_detectada = encontrar_coluna_valor(
          chunk, colunas_valor_preferenciais
      )

    filtrado = chunk.loc[
        chunk[col_mun_detectada].map(normalizar_texto) == alvo_norm
    ].copy()
    del chunk

    if not filtrado.empty:
      if col_val_detectada and col_val_detectada in filtrado.columns:
        filtrado["vl_num"] = converter_valor_br(filtrado[col_val_detectada])
        filtrado["vl_moeda_fmt"] = filtrado["vl_num"].map(formatar_moeda_brl)
      partes.append(filtrado)

    gc.collect()

  df_fm = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
  partes.clear()
  gc.collect()

  if not df_fm.empty:
    df_fm.to_parquet(cache_path, index=False)

  return df_fm, col_val_detectada, f"CSV ({alvo.name})"


def montar_aba_controle(
    titulo: str,
    url: str,
    nome_base: str,
    colunas_valor_preferenciais: list[str],
    colunas_contexto: list[tuple[str, str]],
    auto_baixar_no_inicio: bool = False,
):
  ui.label(titulo).classes("text-h6 font-bold")
  status = ui.label(
      "Clique em 'Carregar Cache' ou 'Baixar e Filtrar'."
  ).classes("text-grey-7")
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  with ui.row():
    btn_cache = ui.button("Carregar Cache")
    btn_baixar = ui.button("Baixar e Filtrar")

  async def executar_carga(
      baixar_se_ausente: bool = False, forcar_reprocessar: bool = False
  ):
    btn_cache.disable()
    btn_baixar.disable()
    status.text = f"Processando {nome_base} para Francisco Morato..."

    try:
      df, col_val, origem = await asyncio.to_thread(
          processar_francisco_morato,
          url,
          nome_base,
          colunas_valor_preferenciais,
          baixar_se_ausente,
          forcar_reprocessar,
      )
    except Exception as exc:
      status.text = f"Erro em {nome_base}: {type(exc).__name__}: {exc}"
      tabela.rows = []
      btn_cache.enable()
      btn_baixar.enable()
      return

    if df.empty:
      status.text = (
          f"{origem} — Sem registros carregados para Francisco Morato em"
          f" {nome_base}."
      )
      tabela.rows = []
      btn_cache.enable()
      btn_baixar.enable()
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

    # Garante que ao menos alguma coluna apareça mesmo que os nomes do CSV variem
    if not campos_dados:
      for col in list(df.columns)[:6]:
        if col not in ("vl_num", "vl_moeda_fmt"):
          campos_dados.append(col)
          colunas_def.append(
              {"name": col, "label": col, "field": col, "align": "left"}
          )

    if "vl_moeda_fmt" in df.columns:
      campos_dados.append("vl_moeda_fmt")
      colunas_def.append({
          "name": "vl_moeda_fmt",
          "label": col_val or "Valor",
          "field": "vl_moeda_fmt",
          "align": "right",
      })

    tabela.columns = colunas_def
    tabela.rows = df[campos_dados].to_dict(orient="records")
    total = df["vl_num"].sum() if "vl_num" in df.columns else 0.0
    status.text = (
        f"{origem} | Francisco Morato: {len(df)} registros | Total"
        f" ({col_val or 'valor'}): {formatar_moeda_brl(total)}"
    )
    btn_cache.enable()
    btn_baixar.enable()

  btn_cache.on_click(
      lambda: executar_carga(baixar_se_ausente=False, forcar_reprocessar=False)
  )
  btn_baixar.on_click(
      lambda: executar_carga(baixar_se_ausente=True, forcar_reprocessar=True)
  )

  cache_path = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"
  if cache_path.exists() or auto_baixar_no_inicio:
    ui.timer(
        0.2,
        lambda: executar_carga(
            baixar_se_ausente=auto_baixar_no_inicio, forcar_reprocessar=False
        ),
        once=True,
    )


@ui.page("/")
def pagina_principal():
  ui.label("Controle Interno — Francisco Morato (2025)").classes(
      "text-h5 font-bold"
  )

  with ui.tabs().classes("w-full") as abas:
    aba_receitas = ui.tab("Receitas")
    aba_despesas = ui.tab("Despesas")

  with ui.tab_panels(abas, value=aba_receitas).classes("w-full"):
    with ui.tab_panel(aba_receitas):
      montar_aba_controle(
          titulo="Receitas — Francisco Morato (2025)",
          url=URL_RECEITAS,
          nome_base="receitas-2025",
          colunas_valor_preferenciais=["vl_arrecadacao"],
          colunas_contexto=[
              ("ds_municipio", "Município"),
              ("ds_orgao", "Órgão"),
              ("mes_referencia", "Mês"),
              ("ds_categoria", "Categoria"),
              ("ds_fonte_recurso", "Fonte de Recurso"),
          ],
          auto_baixar_no_inicio=True,
      )

    with ui.tab_panel(aba_despesas):
      montar_aba_controle(
          titulo="Despesas — Francisco Morato (2025)",
          url=URL_DESPESAS,
          nome_base="despesas-2025",
          colunas_valor_preferenciais=[
              "vl_despesa",
              "vl_pago",
              "vl_liquidado",
              "vl_empenhado",
          ],
          colunas_contexto=[
              ("ds_municipio", "Município"),
              ("ds_orgao", "Órgão"),
              ("mes_referencia", "Mês"),
              ("ds_funcao", "Função"),
              ("ds_fornecedor", "Fornecedor"),
              ("ds_elemento", "Elemento"),
          ],
          auto_baixar_no_inicio=False,
      )


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
