"""
auditar_moneda.py
=================
Muestra paso a paso todas las operaciones de una moneda concreta
combinando Kraken y Bitget, el estado del inventario FIFO tras cada
operación, y cómo se calcula la ganancia/pérdida de cada venta.

Uso:
    python auditar_moneda.py
"""

import os
import pandas as pd
from datetime import datetime, timedelta

# ══════════════════════════════════════════════════════════════
# CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════

MONEDA       = "TAO"
KRAKEN_FILE  = "kraken_ledgers.csv"
BITGET_FILES = ["bitget_spot.csv"]   # añade más tramos si los tienes
AÑO_FISCAL   = 2025

# ══════════════════════════════════════════════════════════════
# CONSTANTES
# ══════════════════════════════════════════════════════════════

STABLECOINS = {"USDT", "USDC", "BUSD", "DAI", "TUSD", "FDUSD"}
FIAT        = {"EUR", "USD", "GBP"} | STABLECOINS

KRAKEN_SYMBOLS = {
    "XXBT": "BTC", "XBT": "BTC", "XETH": "ETH", "XLTC": "LTC",
    "XXLM": "XLM", "XXRP": "XRP", "XZEC": "ZEC", "XXMR": "XMR",
    "ZEUR": "EUR", "ZUSD": "USDT", "ETH2": "ETH", "ETH2.S": "ETH",
    "XBT.M": "BTC", "SOL.S": "SOL", "DOT.S": "DOT", "ADA.S": "ADA",
    "XDOGE": "DOGE",
}

def _ksym(s):
    s = s.strip().upper()
    if s in KRAKEN_SYMBOLS:
        return KRAKEN_SYMBOLS[s]
    s2 = s.replace(".S", "")
    if len(s2) > 3 and s2[0] in ("X", "Z"):
        return s2[1:]
    return s2

def _to_float(val):
    try:
        return float(str(val).replace(",", "").strip())
    except Exception:
        return 0.0

# ══════════════════════════════════════════════════════════════
# PARSEO KRAKEN
# ══════════════════════════════════════════════════════════════

def cargar_kraken(filepath):
    df = pd.read_csv(filepath)
    df.columns = [c.strip() for c in df.columns]
    df["time"]   = pd.to_datetime(df["time"], utc=True)
    df["amount"] = df["amount"].apply(_to_float)
    df["fee"]    = df["fee"].apply(_to_float)
    df["asset"]  = df["asset"].apply(_ksym)
    return df

def extraer_operaciones_kraken(df, moneda):
    ops = []
    trades_df = df[df["type"].isin(["trade", "spend", "receive"])].copy()

    for refid, grupo in trades_df.groupby("refid"):
        filas = grupo.to_dict("records")

        fila_moneda  = next((f for f in filas if f["asset"] == moneda), None)
        if not fila_moneda:
            continue

        fila_eur    = next((f for f in filas if f["asset"] == "EUR"), None)
        fila_stable = next((f for f in filas if f["asset"] in STABLECOINS), None)
        fila_fiat   = fila_eur or fila_stable

        if not fila_fiat:
            ops.append({
                "fecha":         fila_moneda["time"].to_pydatetime(),
                "refid":         refid,
                "tipo":          "buy" if fila_moneda["amount"] > 0 else "sell",
                "cantidad":      abs(fila_moneda["amount"]),
                "fee_moneda":    abs(fila_moneda["fee"]),
                "importe_eur":   None,
                "fee_fiat_eur":  None,
                "fee_total_eur": None,
                "precio_eur":    None,
                "nota":          "SIN PRECIO EUR (trade cripto-cripto) [Kraken]",
            })
            continue

        moneda_fiat  = fila_fiat["asset"]
        importe_fiat = abs(fila_fiat["amount"])
        fee_fiat     = abs(fila_fiat["fee"])
        factor       = 0.93 if moneda_fiat in STABLECOINS else 1.0
        importe_eur  = importe_fiat * factor
        fee_fiat_eur = fee_fiat * factor

        cantidad   = abs(fila_moneda["amount"])
        fee_moneda = abs(fila_moneda["fee"])
        precio_eur = importe_eur / cantidad if cantidad > 0 else 0.0
        fee_eur    = fee_fiat_eur + fee_moneda * precio_eur
        es_compra  = fila_fiat["amount"] < 0

        ops.append({
            "fecha":         fila_moneda["time"].to_pydatetime(),
            "refid":         str(refid),
            "tipo":          "buy" if es_compra else "sell",
            "cantidad":      cantidad,
            "fee_moneda":    fee_moneda,
            "importe_eur":   importe_eur,
            "fee_fiat_eur":  fee_fiat_eur,
            "fee_total_eur": fee_eur,
            "precio_eur":    precio_eur,
            "nota":          "Kraken",
        })

    return ops

# ══════════════════════════════════════════════════════════════
# PARSEO BITGET
# ══════════════════════════════════════════════════════════════

def extraer_operaciones_bitget(files, moneda):
    ops = []
    for filepath in files:
        if not os.path.exists(filepath):
            print(f"  No encontrado: {filepath}")
            continue

        df = pd.read_csv(filepath, skipinitialspace=True, dtype={"order": str})
        df.columns = [c.strip() for c in df.columns]

        date_col   = next((c for c in df.columns if any(k in c.lower() for k in ["date","time"])), None)
        coin_col   = next((c for c in df.columns if any(k in c.lower() for k in ["coin","asset"])), None)
        type_col   = next((c for c in df.columns if "type" in c.lower()), None)
        amount_col = next((c for c in df.columns if "amount" in c.lower()), None)
        fee_col    = next((c for c in df.columns if "fee" in c.lower()), None)
        order_col  = next((c for c in df.columns if "order" in c.lower()), None)

        df[date_col] = pd.to_datetime(df[date_col], utc=True)
        df["_ts"]    = df[date_col].dt.floor("s")

        def _es_trade(f):
            t = str(f.get(type_col, "")).strip().lower()
            return t in ("buy", "sell") and not any(
                x in t for x in ["profit share", "copy trade", "fee", "expense"])

        for ts, grupo in df.groupby("_ts"):
            fecha = ts.to_pydatetime()
            filas = grupo.to_dict("records")

            filas_fiat   = [f for f in filas if str(f.get(coin_col,"")).strip().upper() in FIAT and _es_trade(f)]
            filas_cripto = [f for f in filas if str(f.get(coin_col,"")).strip().upper() not in FIAT and _es_trade(f)]
            filas_moneda = [f for f in filas_cripto if str(f.get(coin_col,"")).strip().upper() == moneda]

            if not filas_moneda or not filas_fiat:
                continue

            pares = set()
            for fila_c in filas_moneda:
                order_c_str = str(fila_c.get(order_col, "")).strip().rstrip(".0")
                fila_fiat = None
                try:
                    order_c_int = int(order_c_str)
                    fila_fiat = next(
                        (f for f in filas_fiat
                         if str(f.get(order_col,"")).strip().rstrip(".0") not in pares
                         and abs(int(str(f.get(order_col,"")).strip().rstrip(".0")) - order_c_int) == 1),
                        None)
                except (ValueError, TypeError):
                    pass

                if fila_fiat is None:
                    fila_fiat = next(
                        (f for f in filas_fiat
                         if str(f.get(order_col,"")).strip().rstrip(".0") not in pares),
                        None)
                if not fila_fiat:
                    continue

                pares.add(str(fila_fiat.get(order_col,"")).strip().rstrip(".0"))

                moneda_fiat  = str(fila_fiat.get(coin_col,"")).strip().upper()
                importe_fiat = abs(_to_float(fila_fiat.get(amount_col, 0)))
                fee_fiat_raw = abs(_to_float(fila_fiat.get(fee_col, 0)))
                factor_eur   = 0.93 if moneda_fiat in STABLECOINS else 1.0
                importe_eur  = importe_fiat * factor_eur
                fee_fiat_eur = fee_fiat_raw * factor_eur

                cantidad   = abs(_to_float(fila_c.get(amount_col, 0)))
                fee_c      = abs(_to_float(fila_c.get(fee_col, 0)))
                tx_type    = str(fila_c.get(type_col,"")).strip().lower()
                precio_eur = importe_eur / cantidad if cantidad > 0 else 0.0
                fee_eur    = fee_fiat_eur + fee_c * precio_eur

                ops.append({
                    "fecha":         fecha,
                    "refid":         order_c_str,
                    "tipo":          "buy" if "buy" in tx_type else "sell",
                    "cantidad":      cantidad,
                    "fee_moneda":    fee_c,
                    "importe_eur":   importe_eur,
                    "fee_fiat_eur":  fee_fiat_eur,
                    "fee_total_eur": fee_eur,
                    "precio_eur":    precio_eur,
                    "nota":          "Bitget",
                })
    return ops

# ══════════════════════════════════════════════════════════════
# SIMULACIÓN FIFO PASO A PASO
# ══════════════════════════════════════════════════════════════

def simular_fifo(ops, moneda, año_fiscal):
    SEP = "=" * 78
    sep = "-" * 78

    print(SEP)
    print(f"  AUDITORIA FIFO — {moneda} — EJERCICIO {año_fiscal}")
    print(f"  Total operaciones: {len(ops)} (todas las fuentes, ordenadas por fecha)")
    print(SEP)

    inventario     = []
    resumen_ventas = []

    for op in ops:
        fecha  = op["fecha"]
        tipo   = op["tipo"]
        cant   = op["cantidad"]
        precio = op["precio_eur"]
        fee    = op["fee_total_eur"] if op.get("fee_total_eur") is not None else 0.0
        refid  = op["refid"]
        fuente = op["nota"]
        nota   = ""

        año_str = f"{fecha.year}" if fecha.year != año_fiscal else f"** {fecha.year} **"
        print(f"\n  {fecha.strftime('%d/%m/%Y %H:%M')}  [{tipo.upper()}]  {fuente}  refid: {refid[:24]}  año: {año_str}")

        if tipo == "buy":
            coste_total = (op["importe_eur"] or 0) + fee
            coste_unit  = coste_total / cant if cant > 0 else 0.0
            inventario.append({
                "cantidad":    cant,
                "coste_unit":  coste_unit,
                "coste_total": coste_total,
                "fecha":       fecha,
                "fuente":      fuente,
            })
            p_str = f"{precio:.4f}" if precio else "desconocido"
            print(f"     COMPRA  {cant:.8f} {moneda}")
            print(f"             Precio:      {p_str} EUR/u")
            print(f"             Fee:         {fee:.6f} EUR")
            print(f"             Coste total: {coste_total:.6f} EUR")
            print(f"             Coste unit:  {coste_unit:.6f} EUR/u")

        elif tipo == "sell":
            ingreso_bruto = (op["importe_eur"] or 0)
            ingreso_neto  = ingreso_bruto - fee

            p_str = f"{precio:.4f}" if precio else "desconocido"
            print(f"     VENTA   {cant:.8f} {moneda}")
            print(f"             Precio:        {p_str} EUR/u")
            print(f"             Ingreso bruto: {ingreso_bruto:.6f} EUR")
            print(f"             Fee venta:     {fee:.6f} EUR")
            print(f"             Ingreso neto:  {ingreso_neto:.6f} EUR")
            print(f"\n             Consumiendo inventario FIFO:")

            restante     = cant
            coste_fifo   = 0.0
            lotes_usados = []

            for lote in inventario:
                if restante <= 1e-10:
                    break
                if lote["cantidad"] <= 0:
                    continue
                if lote["cantidad"] <= restante:
                    usado       = lote["cantidad"]
                    coste_usado = lote["coste_total"]
                    restante   -= usado
                    coste_fifo += coste_usado
                    lotes_usados.append((lote["fecha"], lote["fuente"], usado, lote["coste_unit"], coste_usado))
                    lote["cantidad"]    = 0.0
                    lote["coste_total"] = 0.0
                else:
                    prop        = restante / lote["cantidad"]
                    usado       = restante
                    coste_usado = lote["coste_total"] * prop
                    coste_fifo += coste_usado
                    lotes_usados.append((lote["fecha"], lote["fuente"], usado, lote["coste_unit"], coste_usado))
                    lote["cantidad"]    -= restante
                    lote["coste_total"] -= coste_usado
                    restante = 0.0

            inventario[:] = [l for l in inventario if l["cantidad"] > 1e-10]

            for (f_lote, src, u_cant, u_unit, u_coste) in lotes_usados:
                print(f"               Lote {f_lote.strftime('%d/%m/%Y')} [{src}]: "
                      f"{u_cant:.8f} u x {u_unit:.4f} EUR/u = {u_coste:.6f} EUR")

            if restante > 1e-6:
                print(f"               !! INVENTARIO INSUFICIENTE: faltan {restante:.8f} u")

            ganancia = ingreso_neto - coste_fifo
            emoji    = "GANANCIA" if ganancia >= 0 else "PERDIDA"
            print(f"\n             Coste FIFO:     {coste_fifo:.6f} EUR")
            print(f"             Ingreso neto:   {ingreso_neto:.6f} EUR")
            print(f"             {emoji}:         {ganancia:.6f} EUR")

            # Regla antiaplicación
            aplazada = False
            if ganancia < 0:
                ventana  = timedelta(days=61)
                inicio   = fecha - ventana
                fin      = fecha + ventana
                recompras = [o for o in ops
                             if o["tipo"] == "buy"
                             and inicio <= o["fecha"] <= fin
                             and abs((o["fecha"] - fecha).total_seconds()) > 60]
                if recompras:
                    aplazada = True
                    fechas_r = ", ".join(r["fecha"].strftime("%d/%m/%Y") + f"[{r['nota']}]" for r in recompras)
                    print(f"             !! PERDIDA APLAZADA (regla antiaplicacion)")
                    print(f"                Recompra en: {fechas_r}")

            if fecha.year == año_fiscal:
                resumen_ventas.append({
                    "fecha":    fecha,
                    "cantidad": cant,
                    "ingreso":  ingreso_neto,
                    "coste":    coste_fifo,
                    "ganancia": ganancia,
                    "aplazada": aplazada,
                    "fuente":   fuente,
                })

        # Estado inventario
        total_cant  = sum(l["cantidad"] for l in inventario)
        total_coste = sum(l["coste_total"] for l in inventario)
        print(f"\n     Inventario {moneda}: {total_cant:.8f} u  coste_total={total_coste:.4f} EUR")
        for lote in inventario:
            if lote["cantidad"] > 1e-10:
                print(f"       {lote['fecha'].strftime('%d/%m/%Y')} [{lote['fuente']}]: "
                      f"{lote['cantidad']:.8f} u @ {lote['coste_unit']:.4f} EUR/u")

    # ── Resumen final ──────────────────────────────────────────
    print(f"\n{SEP}")
    print(f"  RESUMEN VENTAS {moneda} EN {año_fiscal}")
    print(SEP)
    print(f"  {'Fecha':<12} {'Cant':>12} {'Ingreso EUR':>13} {'Coste EUR':>12} {'G/P EUR':>12} {'Ap':>4} {'Fuente'}")
    print(sep)

    for v in resumen_ventas:
        ap = "SI" if v["aplazada"] else "NO"
        print(f"  {v['fecha'].strftime('%d/%m/%Y'):<12} "
              f"{v['cantidad']:>12.6f} "
              f"{v['ingreso']:>13.4f} "
              f"{v['coste']:>12.4f} "
              f"{v['ganancia']:>12.4f} "
              f"{ap:>4}  {v['fuente']}")

    print(sep)
    gan  = sum(v["ganancia"] for v in resumen_ventas if not v["aplazada"] and v["ganancia"] > 0)
    per  = sum(v["ganancia"] for v in resumen_ventas if not v["aplazada"] and v["ganancia"] < 0)
    ap   = sum(v["ganancia"] for v in resumen_ventas if v["aplazada"])
    print(f"  Ganancias:                  {gan:>12.4f} EUR")
    print(f"  Perdidas:                   {per:>12.4f} EUR")
    print(f"  Perdidas aplazadas:         {ap:>12.4f} EUR")
    print(f"  SALDO NETO (casilla 1800):  {gan + per:>12.4f} EUR")
    print(SEP)

# ══════════════════════════════════════════════════════════════
# MAIN
# ══════════════════════════════════════════════════════════════

def main():
    ops = []

    # Kraken
    if os.path.exists(KRAKEN_FILE):
        print(f"Cargando {KRAKEN_FILE}...")
        df_k   = cargar_kraken(KRAKEN_FILE)
        ops_k  = extraer_operaciones_kraken(df_k, MONEDA)
        print(f"  Kraken: {len(ops_k)} operaciones de {MONEDA}")
        ops   += ops_k
    else:
        print(f"  Kraken no encontrado: {KRAKEN_FILE}")

    # Bitget
    ops_b = extraer_operaciones_bitget(BITGET_FILES, MONEDA)
    print(f"  Bitget: {len(ops_b)} operaciones de {MONEDA}")
    ops  += ops_b

    if not ops:
        print(f"\nNo se encontraron operaciones de {MONEDA}")
        return

    ops.sort(key=lambda x: x["fecha"])
    print(f"\nTotal: {len(ops)} operaciones de {MONEDA}\n")
    simular_fifo(ops, MONEDA, AÑO_FISCAL)

if __name__ == "__main__":
    main()
