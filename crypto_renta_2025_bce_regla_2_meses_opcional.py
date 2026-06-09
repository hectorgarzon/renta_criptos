"""
crypto_renta_2025_bce.py
========================
Calcula ganancias y pérdidas patrimoniales de criptomonedas para la
declaración de la renta española (ejercicio 2025).

Igual que crypto_renta_2025.py pero usa el tipo de cambio EUR/USD
oficial diario del Banco Central Europeo (BCE) para convertir USDT→EUR,
en lugar de un factor fijo. Requiere conexión a internet solo la primera
vez (descarga el histórico completo y lo guarda en caché local).

Implementa:
  ✅ Método FIFO (obligatorio en España)
  ✅ Regla antiaplicación — ±2 meses en ventas con pérdida
  ✅ Compensación de pérdidas con ganancias patrimoniales
  ✅ Compensación del remanente con rendimientos cap. mobiliario (25%)
  ✅ Tipo de cambio EUR/USD diario oficial del BCE
  ✅ Fees como mayor coste / menor ingreso de transmisión
  ✅ Comisiones de copy trading de Bitget
  ✅ Staking de Kraken (casilla 0033)

Formato esperado:
  Bitget  → columnas: order, Date, Coin, Type, Amount, Fee, Available
  Kraken  → columnas: txid, refid, time, type, subtype, aclass, asset,
                       wallet, amount, fee, balance

Salida:
  informe_ganancias_2025.csv  → operaciones para casilla 1800
  informe_staking_2025.csv    → rendimientos para casilla 0033
  resumen_renta_2025.txt      → resumen con totales y casillas

Uso:
  1. pip install pandas requests
  2. Edita CONFIGURACIÓN con tus nombres de archivo
  3. python crypto_renta_2025_bce.py
"""

import os
import sys
import json
import requests
import pandas as pd
from datetime import datetime, timedelta, timezone
from collections import defaultdict
from dataclasses import dataclass
from typing import List

# ══════════════════════════════════════════════════════════════
# CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════

BITGET_FILES = [
    "bitget_spot.csv",
    # "bitget_spot_2.csv",   # añade más tramos si los tienes
]

KRAKEN_FILE = "kraken_ledgers.csv"

AÑO_FISCAL = 2025

APLICAR_REGLA_DOS_MESES = "--regla-dos-meses" in sys.argv

# ══════════════════════════════════════════════════════════════
# ESTRUCTURAS DE DATOS
# ══════════════════════════════════════════════════════════════

@dataclass
class Lote:
    """Un lote de compra en el inventario FIFO."""
    fecha: datetime
    cantidad: float
    coste_total_eur: float   # incluye fee de compra
    fuente: str

@dataclass
class Operacion:
    """Una venta con su ganancia/pérdida calculada."""
    fecha_venta: datetime
    moneda: str
    cantidad: float
    precio_venta_eur: float
    coste_fifo_total_eur: float
    fee_venta_eur: float
    ganancia_eur: float
    fuente: str
    aplazada: bool = False
    nota: str = ""

@dataclass
class StakingEntry:
    fecha: datetime
    moneda: str
    cantidad: float
    valor_eur: float
    fuente: str

# ══════════════════════════════════════════════════════════════
# UTILIDADES
# ══════════════════════════════════════════════════════════════

def _to_float(val) -> float:
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return 0.0

def _find_col(cols, keywords):
    for kw in keywords:
        for c in cols:
            if kw.lower() in c.lower():
                return c
    return None

# ══════════════════════════════════════════════════════════════
# TIPOS DE CAMBIO BCE (EUR/USD oficial diario)
# ══════════════════════════════════════════════════════════════

BCE_CACHE_FILE = "bce_eurusd_cache.json"
_bce_rates: dict = {}   # {"YYYY-MM-DD": float}  → EUR por 1 USD

def _cargar_tipos_bce():
    """
    Descarga el histórico completo de EUR/USD del BCE si no existe caché.
    URL: data-api.ecb.europa.eu — gratuito, sin API key.
    El tipo publicado es USD por 1 EUR, así que invertimos para EUR/USD.
    """
    global _bce_rates

    # Cargar caché local si existe
    # if os.path.exists(BCE_CACHE_FILE):
    #     with open(BCE_CACHE_FILE) as f:
    #         _bce_rates = json.load(f)
    #     print(f"  📅 BCE: {len(_bce_rates)} tipos de cambio cargados desde caché")
    #     return

    print("  🌐 Descargando tipos de cambio EUR/USD del BCE...")
    url = (
        "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?format=csvdata&startPeriod=2020-01-01"
    )
    try:
        r = requests.get(url, timeout=30)
        r.raise_for_status()
        lines = r.text.strip().splitlines()
        # Formato CSV: cabecera + filas "...,DATE,RATE,..."
        # La columna TIME_PERIOD contiene la fecha y OBS_VALUE el tipo
        header = None
        for line in lines:
            parts = line.split(",")
            if line.startswith("KEY") or line.startswith("SERIES"):
                if header is None:
                    header = [p.strip() for p in parts]
                    continue
            row = dict(zip(header, [p.strip() for p in parts]))
            fecha_str = row.get("TIME_PERIOD", "")
            valor_str = row.get("OBS_VALUE", "")
            if fecha_str and valor_str:
                try:
                    usd_por_eur = float(valor_str)   # USD por 1 EUR
                    eur_por_usd = 1.0 / usd_por_eur  # EUR por 1 USD
                    _bce_rates[fecha_str] = eur_por_usd
                except ValueError:
                    pass
        # Guardar caché
        with open(BCE_CACHE_FILE, "w") as f:
            json.dump(_bce_rates, f)
        print(f"  ✅ BCE: {len(_bce_rates)} tipos descargados y guardados en caché")
    except Exception as e:
        print(f"  ⚠️  Error descargando BCE: {e}. Usando factor fijo 0.93.")

def eur_por_usd(fecha: datetime) -> float:
    """
    Devuelve el tipo de cambio EUR/USD oficial del BCE para una fecha dada.
    Si no hay dato exacto (fin de semana, festivo), busca el día hábil anterior.
    Fallback: 0.93 si no hay datos en absoluto.
    """
    if not _bce_rates:
        return 0.93

    # Buscar el tipo del día o el más reciente anterior
    for dias_atras in range(7):
        fecha_buscar = (fecha - timedelta(days=dias_atras)).strftime("%Y-%m-%d")
        if fecha_buscar in _bce_rates:
            return _bce_rates[fecha_buscar]

    return 0.93  # fallback si no hay dato en 7 días

def usdt_a_eur(importe_usdt: float, fecha: datetime) -> float:
    """Convierte un importe en USDT a EUR usando el tipo BCE del día."""
    return importe_usdt * eur_por_usd(fecha)


STABLECOINS = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD"}
FIAT        = {"EUR", "USD", "GBP"} | STABLECOINS

# ══════════════════════════════════════════════════════════════
# PARSEO DE BITGET
# ══════════════════════════════════════════════════════════════
#
# Formato Bitget (Fund Flow / Spot Transactions):
#   order, Date, Coin, Type, Amount, Fee, Available
#
# Cada trade tiene DOS filas con el mismo timestamp:
#   - Fila A: Coin=USDT,  Type=Sell, Amount=-41.86  (USDT gastados)
#   - Fila B: Coin=ADA,   Type=Buy,  Amount=+64.99  (ADA recibidos)
#
# Precio unitario = USDT_gastados / cantidad_cripto
# ══════════════════════════════════════════════════════════════

def parse_bitget(files: list):
    """
    Devuelve:
      compras    = [{fecha, moneda, cantidad, coste_total_eur, fee_eur, fuente}]
      ventas     = [{fecha, moneda, cantidad, ingreso_total_eur, fee_eur, fuente}]
      copy_fees  = [{fecha, moneda, importe_eur}]
      staking    = []   (Bitget no tiene staking en este CSV)
    """
    compras, ventas, copy_fees = [], [], []

    for filepath in files:
        if not os.path.exists(filepath):
            print(f"  ⚠️  No encontrado: {filepath}")
            continue

        print(f"  📂 Bitget: {filepath}")
        df = pd.read_csv(filepath, skipinitialspace=True)
        df.columns = [c.strip() for c in df.columns]
        print(f"     Columnas: {list(df.columns)}")

        # Normalizar columnas
        date_col   = _find_col(df.columns, ["date", "time", "fecha"])
        coin_col   = _find_col(df.columns, ["coin", "asset", "currency"])
        type_col   = _find_col(df.columns, ["type", "tipo"])
        amount_col = _find_col(df.columns, ["amount", "cantidad", "importe"])
        fee_col    = _find_col(df.columns, ["fee", "comision"])

        if not all([date_col, coin_col, type_col, amount_col]):
            print(f"  ⚠️  No se encontraron columnas necesarias en {filepath}")
            continue

        df[date_col]   = pd.to_datetime(df[date_col], utc=True)
        df[amount_col] = df[amount_col].apply(_to_float)
        if fee_col:
            df[fee_col] = df[fee_col].apply(_to_float)

        # Agrupar filas por timestamp exacto para emparejar USDT ↔ Cripto
        # Tolerancia de 1 segundo por si hay diferencias mínimas
        df["_ts"] = df[date_col].dt.floor("s")  # agrupar por segundo exacto

        for ts, grupo in df.groupby("_ts"):
            fecha = ts.to_pydatetime()
            filas = grupo.to_dict("records")

            # ── Comisiones de copy trading ──────────────────────────
            for fila in filas:
                tx_type = str(fila.get(type_col, "")).strip()
                if any(x in tx_type.lower() for x in ["profit share", "copy trade"]):
                    importe = abs(_to_float(fila.get(amount_col, 0)))
                    copy_fees.append({
                        "fecha":       fecha,
                        "moneda":      str(fila.get(coin_col, "USDT")).strip().upper(),
                        "importe_eur": usdt_a_eur(importe, fecha),
                    })

            # ── Trades normales ──────────────────────────────────────
            # Emparejar cada fila de cripto con su fila de USDT/EUR
            # usando el order id (columna "order"): las filas de un mismo
            # trade tienen order ids consecutivos (N y N-1).
            # Si no hay columna order, emparejamos por importe proporcional.
            order_col = _find_col(df.columns, ["order", "id"])

            # Excluir explicitamente copy fees y cualquier fila que no sea trade puro
            def _es_trade(f):
                t = str(f.get(type_col, "")).strip().lower()
                return t in ("buy", "sell") and not any(
                    x in t for x in ["profit share", "copy trade", "fee", "expense"])

            filas_fiat   = [f for f in filas
                            if str(f.get(coin_col, "")).strip().upper() in FIAT
                            and _es_trade(f)]
            filas_cripto = [f for f in filas
                            if str(f.get(coin_col, "")).strip().upper() not in FIAT
                            and _es_trade(f)]

            if not filas_fiat or not filas_cripto:
                continue

            # Estrategia: emparejar por order id consecutivo usando strings
            # Los order ids de Bitget son N (cripto) y N-1 (fiat) pero son
            # numeros de 64 bits — hay que comparar como strings para no perder precision.
            # Usamos: str(int(order_cripto) - 1) == str(order_fiat)
            pares_procesados = set()

            for fila_c in filas_cripto:
                fila_fiat = None
                if order_col:
                    order_c_str = str(fila_c.get(order_col, "")).strip().rstrip(".0")
                    try:
                        order_c_int = int(order_c_str)
                        # Buscar fila fiat con order = order_c - 1 o order_c + 1
                        fila_fiat = next(
                            (f for f in filas_fiat
                             if str(f.get(order_col, "")).strip().rstrip(".0") not in pares_procesados
                             and abs(int(str(f.get(order_col, "")).strip().rstrip(".0")) - order_c_int) == 1),
                            None
                        )
                    except (ValueError, TypeError):
                        pass

                    if fila_fiat is None:
                        # Fallback: primera fila fiat no usada
                        fila_fiat = next(
                            (f for f in filas_fiat
                             if str(f.get(order_col, "")).strip().rstrip(".0") not in pares_procesados),
                            None
                        )
                else:
                    fila_fiat = filas_fiat[0] if filas_fiat else None

                if not fila_fiat:
                    continue

                if order_col:
                    pares_procesados.add(str(fila_fiat.get(order_col, "")).strip().rstrip(".0"))

                moneda_fiat  = str(fila_fiat.get(coin_col, "USDT")).strip().upper()
                importe_fiat = abs(_to_float(fila_fiat.get(amount_col, 0)))
                fee_fiat_raw = abs(_to_float(fila_fiat.get(fee_col, 0))) if fee_col else 0.0
                factor_eur   = eur_por_usd(fecha) if moneda_fiat in STABLECOINS else 1.0
                importe_eur  = importe_fiat * factor_eur
                fee_fiat_eur = fee_fiat_raw * factor_eur

                moneda   = str(fila_c.get(coin_col, "")).strip().upper()
                cantidad = abs(_to_float(fila_c.get(amount_col, 0)))
                fee_c    = abs(_to_float(fila_c.get(fee_col, 0))) if fee_col else 0.0
                tx_type  = str(fila_c.get(type_col, "")).strip().lower()

                if cantidad == 0:
                    continue

                precio_unit_eur = importe_eur / cantidad if cantidad > 0 else 0.0
                fee_eur         = fee_fiat_eur + fee_c * precio_unit_eur

                if "buy" in tx_type:
                    compras.append({
                        "fecha":           fecha,
                        "moneda":          moneda,
                        "cantidad":        cantidad,
                        "coste_total_eur": importe_eur + fee_eur,
                        "fee_eur":         fee_eur,
                        "precio_unit_eur": precio_unit_eur,
                        "fuente":          "Bitget",
                    })
                elif "sell" in tx_type:
                    ventas.append({
                        "fecha":             fecha,
                        "moneda":            moneda,
                        "cantidad":          cantidad,
                        "ingreso_total_eur": importe_eur - fee_eur,
                        "fee_eur":           fee_eur,
                        "precio_unit_eur":   precio_unit_eur,
                        "fuente":            "Bitget",
                    })

    return compras, ventas, copy_fees

# ══════════════════════════════════════════════════════════════
# PARSEO DE KRAKEN
# ══════════════════════════════════════════════════════════════
#
# Formato Kraken (Ledgers):
#   txid, refid, time, type, subtype, aclass, asset, wallet, amount, fee, balance
#
# Cada trade tiene DOS filas con el mismo refid:
#   - Fila A: asset=BTC,  amount=-0.003  (BTC vendidos)
#   - Fila B: asset=EUR,  amount=+117.03 (EUR recibidos)
#
# Precio = EUR / BTC
# ══════════════════════════════════════════════════════════════

KRAKEN_SYMBOLS = {
    "XXBT": "BTC", "XBT": "BTC", "XETH": "ETH", "XLTC": "LTC",
    "XXLM": "XLM", "XXRP": "XRP", "XZEC": "ZEC", "XXMR": "XMR",
    "ZEUR": "EUR", "ZUSD": "USDT", "ETH2": "ETH", "ETH2.S": "ETH",
    "XBT.M": "BTC", "DOT.S": "DOT", "SOL.S": "SOL", "ADA.S": "ADA",
    "XTZ.S": "XTZ", "ATOM.S": "ATOM", "XDOGE": "DOGE",
}

def _ksym(s: str) -> str:
    s = s.strip().upper()
    if s in KRAKEN_SYMBOLS:
        return KRAKEN_SYMBOLS[s]
    s2 = s.replace(".S", "")
    if len(s2) > 3 and s2[0] in ("X", "Z"):
        return s2[1:]
    return s2

def parse_kraken(filepath: str):
    """
    Devuelve:
      compras  = [{fecha, moneda, cantidad, coste_total_eur, fee_eur, fuente}]
      ventas   = [{fecha, moneda, cantidad, ingreso_total_eur, fee_eur, fuente}]
      staking  = [{fecha, moneda, cantidad, valor_eur, fuente}]
    """
    compras, ventas, staking = [], [], []

    if not os.path.exists(filepath):
        print(f"  ⚠️  No encontrado: {filepath}")
        return compras, ventas, staking

    print(f"  📂 Kraken: {filepath}")
    df = pd.read_csv(filepath)
    df.columns = [c.strip() for c in df.columns]
    print(f"     Columnas: {list(df.columns)}")

    df["time"]   = pd.to_datetime(df["time"], utc=True)
    df["amount"] = df["amount"].apply(_to_float)
    df["fee"]    = df["fee"].apply(_to_float)
    df["asset"]  = df["asset"].apply(_ksym)

    # ── Staking ─────────────────────────────────────────────
    # Kraken no incluye el valor EUR del staking directamente.
    # Usamos las filas de trade del mismo día para estimar el precio,
    # o lo marcamos como "precio desconocido" para revisión manual.
    # Solo filas earn con subtipo "reward" — "autoallocation" son reasignaciones internas que se cancelan
    earn_mask = (df["type"] == "earn") & (df.get("subtype", pd.Series(dtype=str)) == "reward") if "subtype" in df.columns else (df["type"].isin(["staking", "reward"]))
    staking_rows = df[earn_mask | df["type"].isin(["staking", "reward"])].copy()
    # Excluir autoallocation explicitamente
    if "subtype" in staking_rows.columns:
        staking_rows = staking_rows[staking_rows["subtype"] != "autoallocation"]
    for _, row in staking_rows.iterrows():
        if row["time"].year != AÑO_FISCAL:
            continue
        # Buscar precio del activo en trades del mismo día
        precio_eur = _precio_kraken_del_dia(df, row["asset"], row["time"])
        valor_eur  = abs(row["amount"]) * precio_eur if precio_eur else 0.0
        staking.append({
            "fecha":    row["time"].to_pydatetime(),
            "moneda":   row["asset"],
            "cantidad": abs(row["amount"]),
            "valor_eur": valor_eur,
            "precio_estimado": precio_eur is None,
            "fuente":   "Kraken",
        })

    # ── Trades: agrupar por refid ────────────────────────────
    trades_df = df[df["type"].isin(["trade", "spend", "receive"])].copy()  # earn y autoallocation excluidos

    for refid, grupo in trades_df.groupby("refid"):
        filas = grupo.to_dict("records")

        fila_eur    = next((f for f in filas if f["asset"] in ("EUR",)), None)
        fila_usdt   = next((f for f in filas if f["asset"] in STABLECOINS), None)
        fila_fiat   = fila_eur or fila_usdt
        filas_cripto = [f for f in filas if f["asset"] not in FIAT]

        if not fila_fiat or not filas_cripto:
            # Trade cripto-cripto sin EUR: necesitaría precio externo
            # Lo ignoramos por ahora (poco común en Kraken básico)
            continue

        moneda_fiat  = fila_fiat["asset"]
        importe_fiat = abs(fila_fiat["amount"])
        fee_fiat     = abs(fila_fiat["fee"])
        factor_eur   = eur_por_usd(fecha) if moneda_fiat in STABLECOINS else 1.0
        importe_eur  = importe_fiat * factor_eur
        fee_fiat_eur = fee_fiat * factor_eur

        for fila_c in filas_cripto:
            moneda   = fila_c["asset"]
            cantidad = abs(fila_c["amount"])
            fee_c    = abs(fila_c["fee"])
            # Fecha tomada de la fila de la cripto (igual que auditar_moneda.py)
            fecha    = fila_c["time"].to_pydatetime() if hasattr(fila_c["time"], "to_pydatetime") else fila_c["time"]

            if cantidad == 0:
                continue

            precio_unit_eur = importe_eur / cantidad if cantidad > 0 else 0.0
            # Fee: comision EUR + fee en cripto convertido a EUR
            # Identico a auditar_moneda.py
            fee_eur = fee_fiat_eur + fee_c * precio_unit_eur

            if fila_fiat["amount"] < 0:
                # EUR salio -> compramos cripto
                compras.append({
                    "fecha":           fecha,
                    "moneda":          moneda,
                    "cantidad":        cantidad,
                    "coste_total_eur": importe_eur + fee_eur,
                    "fee_eur":         fee_eur,
                    "precio_unit_eur": precio_unit_eur,
                    "fuente":          "Kraken",
                })
            else:
                # EUR entro -> vendimos cripto
                ventas.append({
                    "fecha":             fecha,
                    "moneda":            moneda,
                    "cantidad":          cantidad,
                    "ingreso_total_eur": importe_eur - fee_eur,
                    "fee_eur":           fee_eur,
                    "precio_unit_eur":   precio_unit_eur,
                    "fuente":            "Kraken",
                })

    return compras, ventas, staking

def _precio_kraken_del_dia(df: pd.DataFrame, asset: str, fecha: datetime) -> float:
    """Busca el precio de un activo en los trades de Kraken.
    Intenta primero el mismo dia, luego la semana mas cercana."""
    trades = df[df["type"].isin(["trade", "spend", "receive"])]

    def _buscar_en(subset):
        for _, row in subset.iterrows():
            refid   = row["refid"]
            par_eur = df[(df["refid"] == refid) & (df["asset"] == "EUR")]
            if not par_eur.empty:
                importe_eur = abs(par_eur.iloc[0]["amount"])
                cantidad    = abs(row["amount"])
                if cantidad > 0:
                    return importe_eur / cantidad
        return None

    # 1. Mismo dia
    mismo_dia = trades[(trades["asset"] == asset) & (trades["time"].dt.date == fecha.date())]
    precio = _buscar_en(mismo_dia)
    if precio:
        return precio

    # 2. Misma semana (+-7 dias)
    from datetime import timedelta
    ventana = trades[
        (trades["asset"] == asset) &
        (trades["time"] >= fecha - timedelta(days=7)) &
        (trades["time"] <= fecha + timedelta(days=7))
    ]
    precio = _buscar_en(ventana)
    if precio:
        return precio

    # 3. Mismo mes
    mismo_mes = trades[
        (trades["asset"] == asset) &
        (trades["time"].dt.year == fecha.year) &
        (trades["time"].dt.month == fecha.month)
    ]
    return _buscar_en(mismo_mes)

# ══════════════════════════════════════════════════════════════
# MOTOR FIFO
# ══════════════════════════════════════════════════════════════

def _consumir_fifo(lotes: list, cantidad_necesaria: float, moneda: str, fecha: datetime) -> float:
    """Consume lotes FIFO. Devuelve coste total de adquisición en EUR."""
    coste     = 0.0
    restante  = cantidad_necesaria

    for lote in lotes[:]:
        if restante <= 1e-10:
            break
        if lote.cantidad <= restante:
            coste       += lote.coste_total_eur
            restante    -= lote.cantidad
            lote.cantidad = 0.0
        else:
            prop              = restante / lote.cantidad
            coste            += lote.coste_total_eur * prop
            lote.coste_total_eur *= (1 - prop)
            lote.cantidad    -= restante
            restante          = 0.0

    lotes[:] = [l for l in lotes if l.cantidad > 1e-10]

    if restante > 1e-6:
        print(f"  ⚠️  Inventario insuficiente: {moneda} el {fecha.date()} — faltan {restante:.8f}")

    return coste

def calcular_fifo(compras_raw: list, ventas_raw: list) -> List[Operacion]:
    """
    Aplica FIFO sobre todas las operaciones ordenadas por fecha.
    Incluye compras fuera de 2025 para construir el inventario correcto.
    """
    todas = (
        [{"op": "compra", **c} for c in compras_raw] +
        [{"op": "venta",  **v} for v in ventas_raw]
    )
    todas.sort(key=lambda x: x["fecha"])

    inventario: dict[str, List[Lote]] = defaultdict(list)
    operaciones: List[Operacion]      = []
    total = len(todas)

    print(f"\n  📊 Procesando {total} operaciones con FIFO...")

    for i, op in enumerate(todas, 1):
        fecha  = op["fecha"]
        moneda = op["moneda"]
        fuente = op["fuente"]

        if op["op"] == "compra":
            cant        = op["cantidad"]
            coste_total = op["coste_total_eur"]
            lote        = Lote(fecha, cant, coste_total, fuente)
            inventario[moneda].append(lote)
            precio_u    = op.get("precio_unit_eur", coste_total / cant if cant else 0)
            print(f"  [{i:>4}/{total}] COMPRA  {cant:.6f} {moneda} "
                  f"@ {precio_u:.4f} EUR/u  coste={coste_total:.2f} EUR  ({fuente})")

        elif op["op"] == "venta":
            cant          = op["cantidad"]
            ingreso_neto  = op["ingreso_total_eur"]
            fee_eur       = op["fee_eur"]
            precio_u      = op.get("precio_unit_eur", 0)

            # Siempre consumir inventario FIFO, aunque la venta sea anterior a
            # AÑO_FISCAL — si no, el inventario queda incorrecto para ventas posteriores
            coste_fifo    = _consumir_fifo(inventario[moneda], cant, moneda, fecha)
            ganancia      = ingreso_neto - coste_fifo
            emoji         = "📈" if ganancia >= 0 else "📉"

            # Solo registrar como operación fiscal si es del año fiscal
            if fecha.year == AÑO_FISCAL:
                operaciones.append(Operacion(
                    fecha_venta          = fecha,
                    moneda               = moneda,
                    cantidad             = cant,
                    precio_venta_eur     = precio_u,
                    coste_fifo_total_eur = coste_fifo,
                    fee_venta_eur        = fee_eur,
                    ganancia_eur         = ganancia,
                    fuente               = fuente,
                ))
                print(f"  [{i:>4}/{total}] VENTA   {cant:.6f} {moneda} "
                      f"@ {precio_u:.4f} EUR/u  G/P={ganancia:.2f} EUR {emoji}  ({fuente})")
            else:
                print(f"  [{i:>4}/{total}] VENTA   {cant:.6f} {moneda} "
                      f"@ {precio_u:.4f} EUR/u  [año anterior, consume inventario]  ({fuente})")

    # Aplicar regla antiaplicación
    if APLICAR_REGLA_DOS_MESES:
        _regla_antiaplicacion(operaciones, compras_raw)

    return operaciones

# ══════════════════════════════════════════════════════════════
# REGLA ANTIAPLICACIÓN (art. 33.5.g LIRPF)
# ══════════════════════════════════════════════════════════════

def _regla_antiaplicacion(operaciones: List[Operacion], compras_raw: list):
    """
    Si una venta genera pérdida y el mismo activo se recompra en los
    2 meses anteriores O posteriores, la pérdida queda aplazada.
    """
    print("\n  🔍 Verificando regla antiaplicación (±2 meses)...")
    VENTANA = timedelta(days=61)

    for op in operaciones:
        if op.ganancia_eur >= 0:
            continue

        inicio = op.fecha_venta - VENTANA
        fin    = op.fecha_venta + VENTANA

        recompras = [
            c for c in compras_raw
            if c["moneda"] == op.moneda
            and inicio <= c["fecha"] <= fin
            and abs((c["fecha"] - op.fecha_venta).total_seconds()) > 60
        ]

        if recompras:
            op.aplazada = True
            fechas      = ", ".join(c["fecha"].strftime("%d/%m/%Y") for c in recompras)
            op.nota     = f"Pérdida aplazada — recompra detectada en: {fechas}"
            print(f"     ⚠️  {op.moneda} {op.fecha_venta.date()}: "
                  f"{op.ganancia_eur:.2f} EUR APLAZADA ({op.nota})")

# ══════════════════════════════════════════════════════════════
# COMPENSACIÓN DE PÉRDIDAS (art. 49 LIRPF)
# ══════════════════════════════════════════════════════════════

def calcular_compensacion(ops: List[Operacion], staking: list, copy_fees_eur: float) -> dict:
    ops_vigentes  = [o for o in ops if not o.aplazada]
    ops_aplazadas = [o for o in ops if o.aplazada]

    ganancias = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur > 0)
    perdidas  = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur < 0)
    saldo     = ganancias + perdidas

    total_staking = sum(s["valor_eur"] for s in staking if s.get("fecha") and
                        s["fecha"].year == AÑO_FISCAL)

    comp_cruzada = 0.0
    remanente    = 0.0
    if saldo < 0 and total_staking > 0:
        limite       = total_staking * 0.25
        comp_cruzada = min(abs(saldo), limite)
        remanente    = abs(saldo) - comp_cruzada
    elif saldo < 0:
        remanente = abs(saldo)

    # Las comisiones de copy trading reducen las ganancias patrimoniales
    saldo_neto = saldo - copy_fees_eur

    return {
        "ganancias":          ganancias,
        "perdidas":           perdidas,
        "saldo_patrimonial":  saldo_neto,
        "perdidas_aplazadas": sum(o.ganancia_eur for o in ops_aplazadas),
        "ops_aplazadas":      ops_aplazadas,
        "total_staking":      total_staking,
        "copy_fees_eur":      copy_fees_eur,
        "comp_cruzada":       comp_cruzada,
        "remanente":          remanente,
        "casilla_1800":       max(saldo_neto, 0.0),
        "casilla_0033":       max(total_staking - comp_cruzada, 0.0),
    }

# ══════════════════════════════════════════════════════════════
# GENERACIÓN DE INFORMES
# ══════════════════════════════════════════════════════════════

def generar_csv_ganancias(ops: List[Operacion]):
    # -- Detalle operacion a operacion --
    rows = [{
        "Fecha venta":                  o.fecha_venta.strftime("%d/%m/%Y"),
        "Moneda":                       o.moneda,
        "Cantidad vendida":             round(o.cantidad, 8),
        "Precio venta EUR/u":           round(o.precio_venta_eur, 4),
        "Coste FIFO total EUR":         round(o.coste_fifo_total_eur, 2),
        "Fee venta EUR":                round(o.fee_venta_eur, 2),
        "Ganancia Perdida EUR":         round(o.ganancia_eur, 2),
        "Aplazada antiaplicacion":      "SI" if o.aplazada else "NO",
        "Fuente":                       o.fuente,
        "Notas":                        o.nota,
    } for o in ops]
    pd.DataFrame(rows).to_csv("informe_ganancias_2025.csv", index=False, sep=";")
    print("  OK informe_ganancias_2025.csv")

    # -- Resumen agrupado por moneda --
    resumen_rows = []
    for moneda in sorted(set(o.moneda for o in ops)):
        ops_m         = [o for o in ops if o.moneda == moneda]
        ops_vigentes  = [o for o in ops_m if not o.aplazada]
        ops_aplazadas = [o for o in ops_m if o.aplazada]
        ganancias_m   = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur > 0)
        perdidas_m    = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur < 0)
        aplazadas_m   = sum(o.ganancia_eur for o in ops_aplazadas)
        resumen_rows.append({
            "Moneda":                 moneda,
            "N operaciones":          len(ops_m),
            "Ganancias EUR":          round(ganancias_m, 2),
            "Perdidas EUR":           round(perdidas_m, 2),
            "Perdidas aplazadas EUR": round(aplazadas_m, 2),
            "Saldo neto EUR":         round(ganancias_m + perdidas_m, 2),
        })
    # Fila de total
    resumen_rows.append({
        "Moneda":                 "TOTAL",
        "N operaciones":          sum(r["N operaciones"]          for r in resumen_rows),
        "Ganancias EUR":          round(sum(r["Ganancias EUR"]          for r in resumen_rows), 2),
        "Perdidas EUR":           round(sum(r["Perdidas EUR"]           for r in resumen_rows), 2),
        "Perdidas aplazadas EUR": round(sum(r["Perdidas aplazadas EUR"] for r in resumen_rows), 2),
        "Saldo neto EUR":         round(sum(r["Saldo neto EUR"]         for r in resumen_rows), 2),
    })
    pd.DataFrame(resumen_rows).to_csv("resumen_por_moneda_2025.csv", index=False, sep=";")
    print("  OK resumen_por_moneda_2025.csv")

def generar_csv_staking(staking: list):
    rows = []
    for s in staking:
        if s["fecha"].year != AÑO_FISCAL:
            continue
        rows.append({
            "Fecha":              s["fecha"].strftime("%d/%m/%Y"),
            "Moneda":             s["moneda"],
            "Cantidad recibida":  round(s["cantidad"], 8),
            "Valor EUR":          round(s["valor_eur"], 2),
            "Precio estimado":    "⚠️ Revisar" if s.get("precio_estimado") else "OK",
            "Fuente":             s["fuente"],
        })
    pd.DataFrame(rows).to_csv("informe_staking_2025.csv", index=False, sep=";")
    print("  ✅ informe_staking_2025.csv")

def generar_resumen(c: dict, ops: List[Operacion] = None, compras_raw: list = None):
    SEP = "═" * 62
    sep = "─" * 62
    if compras_raw is None:
        compras_raw = []

    def f(label, valor):
        signo = "+" if valor >= 0 else ""
        return f"  {label:<44} {signo}{valor:>9.2f} EUR"

    lineas = [
        SEP,
        "  RESUMEN FISCAL CRIPTOMONEDAS — EJERCICIO 2025",
        SEP, "",
        "  GANANCIAS Y PÉRDIDAS PATRIMONIALES (Casilla 1800)",
        sep,
        f("Ganancias realizadas:",         c["ganancias"]),
        f("Pérdidas realizadas:",          c["perdidas"]),
        f("Comisiones copy trading (**):", -c["copy_fees_eur"]),
        f("Pérdidas aplazadas (*):",       c["perdidas_aplazadas"]),
        sep,
        f("Saldo neto patrimonial:",       c["saldo_patrimonial"]),
        "",
        "  RENDIMIENTOS CAPITAL MOBILIARIO (Casilla 0033)",
        sep,
        f("Staking Kraken:",               c["total_staking"]),
        "",
    ]

    if c["saldo_patrimonial"] < 0:
        lineas += [
            "  COMPENSACIÓN CRUZADA (art. 49 LIRPF)",
            sep,
            f("Pérdidas a compensar:",           abs(c["saldo_patrimonial"])),
            f("Límite (25% × staking):",         c["total_staking"] * 0.25),
            f("Compensación aplicada:",          c["comp_cruzada"]),
            f("Remanente a trasladar (4 años):", c["remanente"]),
            "",
        ]

    # Bloque por moneda
    if ops:
        lineas += ["  DETALLE POR MONEDA", sep]
        for moneda in sorted(set(o.moneda for o in ops)):
            ops_m        = [o for o in ops if o.moneda == moneda and not o.aplazada]
            ops_ap       = [o for o in ops if o.moneda == moneda and o.aplazada]
            # Solo operaciones vigentes (no aplazadas)
            ops_vigentes = [o for o in ops_m if not o.aplazada]
            gan_m        = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur > 0)
            per_m        = sum(o.ganancia_eur for o in ops_vigentes if o.ganancia_eur < 0)
            ap_m         = sum(o.ganancia_eur for o in ops_ap)
            fee_m        = sum(o.fee_venta_eur for o in ops_vigentes)
            # Coste bruto (incluye fees de compra) y fees de compra por separado
            coste_m      = sum(o.coste_fifo_total_eur for o in ops_vigentes)
            fee_compra_m = sum(o["fee_eur"] for o in compras_raw if o["moneda"] == moneda and o["fecha"].year == AÑO_FISCAL)
            venta_m      = sum(o.cantidad * o.precio_venta_eur for o in ops_vigentes)  # Ingreso bruto (sin fees de venta)
            saldo_m      = gan_m + per_m  # Ganancia neta (ya incluye fees de venta)
            pura_m       = saldo_m + ap_m  # Ganancia neta + pérdidas aplazadas
            emoji        = "+" if saldo_m >= 0 else ""
            pura_emoji   = "+" if pura_m >= 0 else ""
            ap_str       = f"  [aplazada: {ap_m:.2f}]" if ops_ap else ""
            # Mostrar fees entre paréntesis
            coste_str = f"{coste_m:>10.2f} (incl. fee: {fee_compra_m:>6.2f})" if fee_compra_m else f"{coste_m:>10.2f}"
            venta_str = f"{venta_m:>10.2f} (NO incl. fee: {fee_m:>6.2f})" if fee_m else f"{venta_m:>10.2f}"
            venta_pura = coste_m + pura_m
            venta_pura_str = f"{venta_pura:>10.2f} (NO incl. fee: {fee_m:>6.2f})" if fee_m else f"{venta_m:>10.2f}"
            lineas.append(
                f"  {moneda:<8}  coste={coste_str} venta pura={venta_pura_str} venta={venta_str}  "
                f"gan={gan_m:>10.2f}  per={per_m:>10.2f}  "
                f"fee={fee_m:>8.2f}  "
                f"saldo={emoji}{saldo_m:>10.2f}  "
                f"ganancia pura={pura_emoji}{pura_m:>10.2f}{ap_str}"
            )
        lineas.append("")

    lineas += [
        "  LO QUE DECLARAS",
        SEP,
        f("▶ Casilla 1800 (G/P patrimonial):", c["casilla_1800"]),
        f("▶ Casilla 0033 (Staking neto):",    c["casilla_0033"]),
        "",
    ]

    if c["ops_aplazadas"]:
        lineas += ["  PÉRDIDAS APLAZADAS — DETALLE", sep]
        for op in c["ops_aplazadas"]:
            lineas.append(
                f"    {op.fecha_venta.date()}  {op.moneda:<8}"
                f"  {op.ganancia_eur:>10.2f} EUR  {op.nota}"
            )
        lineas.append("")

    lineas += [
        "  NOTAS",
        sep,
        "  (*) Aplazadas por regla antiaplicación (art. 33.5.g LIRPF).",
        "      Se integran cuando se vende definitivamente el activo",
        "      recomprado en la ventana de ±2 meses.",
        "  (**) Las comisiones de copy trading reducen tu ganancia neta.",
        "       El importe en EUR usa el tipo de cambio oficial diario del BCE.",
        "       2025). Ajústalo si tienes el tipo de cambio exacto.",
        "  Este informe es orientativo. Consúltalo con un asesor fiscal.",
        SEP,
    ]

    texto = "\n".join(lineas)
    with open("resumen_renta_2025.txt", "w", encoding="utf-8") as f:
        f.write(texto)
    print("  ✅ resumen_renta_2025.txt")
    print()
    print(texto)

# ══════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════

def main():
    print("\n🚀 Calculadora fiscal crypto España 2025 (sin API externa)")
    print("═" * 62)

    print("\n📅 Cargando tipos de cambio BCE...")
    _cargar_tipos_bce()

    print("\n📥 Leyendo archivos...")
    b_compras, b_ventas, copy_fees_raw = parse_bitget(BITGET_FILES)
    k_compras, k_ventas, k_staking    = parse_kraken(KRAKEN_FILE)

    compras_all = b_compras + k_compras
    ventas_all  = b_ventas  + k_ventas

    print(f"\n  Total compras:  {len(compras_all)}")
    print(f"  Total ventas:   {len(ventas_all)}")
    print(f"  Copy fees:      {len(copy_fees_raw)}")
    print(f"  Staking:        {len(k_staking)}")

    if not compras_all and not ventas_all:
        print("\n⚠️  Sin operaciones. Revisa CONFIGURACIÓN con los nombres de tus archivos.")
        sys.exit(1)

    # FIFO + regla antiaplicación
    operaciones = calcular_fifo(compras_all, ventas_all)

    # Copy fees total EUR
    copy_fees_eur = sum(f["importe_eur"] for f in copy_fees_raw)
    if copy_fees_raw:
        print(f"\n  💸 Comisiones copy trading: {copy_fees_eur:.2f} EUR")

    # Compensación
    comp = calcular_compensacion(operaciones, k_staking, copy_fees_eur)

    # Informes
    print("\n📄 Generando informes...")
    generar_csv_ganancias(operaciones)
    generar_csv_staking(k_staking)
    generar_resumen(comp, operaciones, compras_all)

    print("\n✅ Hecho.")
    print("   informe_ganancias_2025.csv  → datos para casilla 1800")
    print("   informe_staking_2025.csv    → datos para casilla 0033")
    print("   resumen_renta_2025.txt      → resumen con totales")

if __name__ == "__main__":
    main()
