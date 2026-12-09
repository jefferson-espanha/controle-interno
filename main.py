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


def gerar_parquet_francisco_morato(
    nome_base: str, nome_arquivo_zip: str
) -> Path | None:
  url = f"{BASE_URL}/{nome_arquivo_zip}"
  PASTA_TRABALHO.mkdir(exist_ok=True)
  zip_path = PASTA_TRABALHO / nome_arquivo_zip
  extract_dir = PASTA_TRABALHO / nome_base
  saida_parquet = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"

  with requests.get(url, stream=True, timeout=600) as resp:
    resp.raise_for_status()
    with open(zip_path, "wb") as f:
      for chunk in resp.iter_content(chunk_size=1024 * 1024):
        if chunk:
          f.write(chunk)

  extract_dir.mkdir(exist_ok=True)
  with zipfile.ZipFile(zip_path, "r") as zf:
    zf.extractall(extract_dir)

  if zip_path.exists():
    zip_path.unlink()

  csv_alvo = escolher_csv(extract_dir, nome_base)
  if not csv_alvo or not csv_alvo.exists():
    return None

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

  df_fm = pd.concat(partes, ignore_index=True) if partes else pd.DataFrame()
  partes.clear()
  gc.collect()

  if not df_fm.empty:
    df_fm.to_parquet(saida_parquet, index=False)
    return saida_parquet
  return None


def ler_parquet_seguro(
    nome_base: str, colunas_valor_preferenciais: list[str]
) -> tuple[pd.DataFrame, str | None, str]:
  cache_path = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"
  if not cache_path.exists():
    return (
        pd.DataFrame(),
        None,
        f"Arquivo {cache_path.name} ainda não gerado neste servidor.",
    )

  df = pd.read_parquet(cache_path)
  if df.empty:
    return df, None, f"{cache_path.name} está vazio."

  col_val = encontrar_coluna_valor(df, colunas_valor_preferenciais)
  if col_val:
    df["vl_num"] = converter_valor_br(df[col_val])
    df["vl_moeda_fmt"] = df["vl_num"].map(formatar_moeda_brl)

  gc.collect()
  return df, col_val, f"Carregado de {cache_path.name}"


def montar_aba_controle(
    titulo: str,
    nome_base: str,
    nome_arquivo_zip: str,
    colunas_valor_preferenciais: list[str],
    colunas_contexto: list[tuple[str, str]],
):
  ui.label(titulo).classes("text-h6 font-bold")
  status = ui.label(
      "Verificando cache ou aguardando geração no servidor..."
  ).classes("text-grey-7")
  tabela = ui.table(columns=[], rows=[], pagination={"rowsPerPage": 25}).classes(
      "w-full"
  )

  with ui.row():
    btn_carregar = ui.button("Carregar Parquet")
    btn_gerar = ui.button("Gerar Parquet no Render")

  def preencher_tabela(df: pd.DataFrame, col_val: str | None, origem: str):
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

  async def carregar_existente():
    btn_carregar.disable()
    btn_gerar.disable()
    status.text = f"Lendo cache de {nome_base}..."
    try:
      df, col_val, origem = await asyncio.to_thread(
          ler_parquet_seguro,
          nome_base,
          colunas_valor_preferenciais,
      )
      if df.empty:
        status.text = (
            f"{origem} Clique em 'Gerar Parquet no Render' para baixar e"
            " filtrar."
        )
        tabela.rows = []
      else:
        preencher_tabela(df, col_val, origem)
    except Exception as exc:
      status.text = f"Erro ao ler {nome_base}: {type(exc).__name__}: {exc}"
      tabela.rows = []
    finally:
      btn_carregar.enable()
      btn_gerar.enable()

  async def gerar_e_carregar():
    btn_carregar.disable()
    btn_gerar.disable()
    status.text = (
        f"Baixando {nome_arquivo_zip} e filtrando Francisco Morato no"
        " servidor..."
    )
    try:
      arquivo_gerado = await asyncio.to_thread(
          gerar_parquet_francisco_morato,
          nome_base,
          nome_arquivo_zip,
      )
      if not arquivo_gerado:
        status.text = (
            f"Nenhum registro de Francisco Morato encontrado para {nome_base}."
        )
        tabela.rows = []
        return

      df, col_val, origem = await asyncio.to_thread(
          ler_parquet_seguro,
          nome_base,
          colunas_valor_preferenciais,
      )
      if df.empty:
        status.text = origem
        tabela.rows = []
      else:
        preencher_tabela(df, col_val, f"Gerado e {origem.lower()}")
    except Exception as exc:
      status.text = (
          f"Erro ao gerar {nome_base} no Render: {type(exc).__name__}: {exc}"
      )
      tabela.rows = []
    finally:
      btn_carregar.enable()
      btn_gerar.enable()

  btn_carregar.on_click(carregar_existente)
  btn_gerar.on_click(gerar_e_carregar)

  cache_path = PASTA_TRABALHO / f"francisco_morato_{nome_base}.parquet"
  if cache_path.exists():
    ui.timer(0.15, carregar_existente, once=True)
  else:
    status.text = (
        f"Sem arquivo {cache_path.name} ainda. Clique em 'Gerar Parquet no"
        " Render'."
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
          nome_base="receitas-2025",
          nome_arquivo_zip="receitas-2025.zip",
          colunas_valor_preferenciais=["vl_arrecadacao"],
          colunas_contexto=[
              ("ds_municipio", "Município"),
              ("ds_orgao", "Órgão"),
              ("mes_referencia", "Mês"),
              ("ds_categoria", "Categoria"),
              ("ds_fonte_recurso", "Fonte de Recurso"),
          ],
      )

    with ui.tab_panel(aba_despesas):
      montar_aba_controle(
          titulo="Despesas — Francisco Morato (2025)",
          nome_base="despesas-2025",
          nome_arquivo_zip="despesas-2025.zip",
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
      )


ui.run(
    host="0.0.0.0",
    port=int(os.environ.get("PORT", 8080)),
    reload=False,
    show=False,
)
