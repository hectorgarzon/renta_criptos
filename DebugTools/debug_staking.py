"""
debug_staking.py - Muestra todas las filas de staking del CSV de Kraken
"""
import pandas as pd

KRAKEN_FILE = "kraken_ledgers.csv"
AÑO_FISCAL  = 2025

KRAKEN_SYMBOLS = {
    "XXBT": "BTC", "XBT": "BTC", "XETH": "ETH", "XLTC": "LTC",
    "XXLM": "XLM", "XXRP": "XRP", "XZEC": "ZEC", "XXMR": "XMR",
    "ZEUR": "EUR", "ZUSD": "USDT", "ETH2": "ETH", "ETH2.S": "ETH",
    "XBT.M": "BTC", "SOL.S": "SOL", "DOT.S": "DOT", "ADA.S": "ADA",
    "XTZ.S": "XTZ", "ATOM.S": "ATOM",
}

def _ksym(s):
    s = s.strip().upper()
    if s in KRAKEN_SYMBOLS:
        return KRAKEN_SYMBOLS[s]
    s2 = s.replace(".S", "")
    if len(s2) > 3 and s2[0] in ("X", "Z"):
        return s2[1:]
    return s2

df = pd.read_csv(KRAKEN_FILE)
df.columns = [c.strip() for c in df.columns]
df["time"] = pd.to_datetime(df["time"], utc=True)

print(f"Total filas: {len(df)}")
print(f"Tipos distintos: {df['type'].unique()}\n")

# Todas las filas que puedan ser staking
mask = df["type"].str.lower().isin(["staking", "reward", "earn"]) | df["asset"].str.contains(r"\.S$", na=False)
staking_df = df[mask].copy()
staking_df["asset_norm"] = staking_df["asset"].apply(_ksym)

print(f"Filas de staking encontradas: {len(staking_df)}")
print(f"Del año {AÑO_FISCAL}: {len(staking_df[staking_df['time'].dt.year == AÑO_FISCAL])}\n")

print(staking_df[["time", "asset", "asset_norm", "type", "amount", "fee"]].to_string())

# Mostrar subtipos si existe la columna
if "subtype" in df.columns:
    print("\n=== SUBTIPOS DE EARN ===")
    earn_df = df[df["type"].str.lower() == "earn"]
    print(earn_df[["time", "asset", "subtype", "amount"]].to_string())
else:
    print("\n(no hay columna subtype)")
    print("\n=== MUESTRA FILAS EARN (primeras 20) ===")
    earn_df = df[df["type"].str.lower() == "earn"]
    print(earn_df[["time", "asset", "type", "amount"]].head(20).to_string())
    print(f"\nTotal filas earn: {len(earn_df)}")
    print(f"Amounts positivos: {len(earn_df[earn_df['amount'] > 0])}")
    print(f"Amounts negativos: {len(earn_df[earn_df['amount'] < 0])}")
    print(f"Suma amounts positivos: {earn_df[earn_df['amount'] > 0]['amount'].sum():.6f}")
    print(f"Suma amounts negativos: {earn_df[earn_df['amount'] < 0]['amount'].sum():.6f}")
