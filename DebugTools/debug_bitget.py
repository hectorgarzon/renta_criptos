"""
debug_bitget.py
===============
Muestra exactamente como el script parsea las filas de una moneda concreta
en el CSV de Bitget, para identificar por que no aparece en el resultado.

Uso:
    python debug_bitget.py
"""

import pandas as pd

BITGET_FILE = "bitget_spot.csv"   # cambia si tu archivo tiene otro nombre
MONEDA      = "RON"               # moneda a investigar

STABLECOINS = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD"}
FIAT        = {"EUR", "USD", "GBP"} | STABLECOINS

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

# ── Cargar CSV ──────────────────────────────────────────────
df = pd.read_csv(BITGET_FILE, skipinitialspace=True)
df.columns = [c.strip() for c in df.columns]
print(f"Columnas: {list(df.columns)}")
print(f"Total filas: {len(df)}\n")

date_col   = _find_col(df.columns, ["date", "time", "fecha"])
coin_col   = _find_col(df.columns, ["coin", "asset", "currency"])
type_col   = _find_col(df.columns, ["type", "tipo"])
amount_col = _find_col(df.columns, ["amount", "cantidad", "importe"])
fee_col    = _find_col(df.columns, ["fee", "comision"])
order_col  = _find_col(df.columns, ["order", "id"])

print(f"date_col={date_col}, coin_col={coin_col}, type_col={type_col}")
print(f"amount_col={amount_col}, fee_col={fee_col}, order_col={order_col}\n")

df[date_col]   = pd.to_datetime(df[date_col], utc=True)
df[amount_col] = df[amount_col].apply(_to_float)

# ── Todas las filas de la moneda ────────────────────────────
filas_moneda = df[df[coin_col].astype(str).str.strip().str.upper() == MONEDA]
print(f"=== Todas las filas de {MONEDA} ({len(filas_moneda)} filas) ===")
print(filas_moneda[[date_col, coin_col, type_col, amount_col, order_col if order_col else coin_col]].to_string())
print()

# ── Para cada fila de la moneda, mostrar su timestamp y las filas del grupo ──
df["_ts"] = df[date_col].dt.floor("s")

for ts, grupo in df.groupby("_ts"):
    # Solo grupos que contengan la moneda
    if not any(str(r).strip().upper() == MONEDA for r in grupo[coin_col]):
        continue

    fecha = ts
    print(f"\n{'='*70}")
    print(f"GRUPO timestamp: {fecha}  ({len(grupo)} filas)")
    print(f"{'='*70}")
    print(grupo[[order_col if order_col else coin_col, coin_col, type_col, amount_col, fee_col if fee_col else coin_col]].to_string())

    filas = grupo.to_dict("records")

    # Reproducir exactamente la logica del script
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

    print(f"\n  filas_fiat   ({len(filas_fiat)}):")
    for f in filas_fiat:
        print(f"    order={f.get(order_col,'')}  coin={f.get(coin_col,'')}  type={f.get(type_col,'')}  amount={f.get(amount_col,'')}")

    print(f"  filas_cripto ({len(filas_cripto)}):")
    for f in filas_cripto:
        print(f"    order={f.get(order_col,'')}  coin={f.get(coin_col,'')}  type={f.get(type_col,'')}  amount={f.get(amount_col,'')}")

    if not filas_fiat:
        print("  ❌ SIN filas_fiat — trade ignorado")
    elif not filas_cripto:
        print("  ❌ SIN filas_cripto — trade ignorado")
    else:
        # Emparejamiento por order id
        pares_procesados = set()
        for fila_c in filas_cripto:
            order_c_str = str(fila_c.get(order_col, "")).strip().rstrip(".0")
            try:
                order_c_int = int(order_c_str)
                fila_fiat = next(
                    (f for f in filas_fiat
                     if str(f.get(order_col, "")).strip().rstrip(".0") not in pares_procesados
                     and abs(int(str(f.get(order_col, "")).strip().rstrip(".0")) - order_c_int) == 1),
                    None
                )
            except (ValueError, TypeError):
                fila_fiat = None

            if fila_fiat is None:
                fila_fiat = next(
                    (f for f in filas_fiat
                     if str(f.get(order_col, "")).strip().rstrip(".0") not in pares_procesados),
                    None
                )

            if fila_fiat:
                pares_procesados.add(str(fila_fiat.get(order_col, "")).strip().rstrip(".0"))
                importe = abs(_to_float(fila_fiat.get(amount_col, 0)))
                cant    = abs(_to_float(fila_c.get(amount_col, 0)))
                precio  = importe / cant if cant > 0 else 0
                print(f"\n  OK EMPAREJADO:")
                print(f"     cripto: order={order_c_str}  {fila_c.get(coin_col,'')}  {fila_c.get(type_col,'')}  {cant}")
                print(f"     fiat:   order={str(fila_fiat.get(order_col,'')).strip()}  {fila_fiat.get(coin_col,'')}  {fila_fiat.get(type_col,'')}  {importe}")
                print(f"     precio: {precio:.4f} EUR/u")
                print(f"     anyo:   {fecha.year}  -> {'DECLARABLE 2025' if fecha.year == 2025 else 'anyo anterior'}")
            else:
                print(f"\n  ERROR SIN PAREJA para order={order_c_str}  {fila_c.get(coin_col,'')}")
