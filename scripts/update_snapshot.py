import json
from datetime import datetime, timezone, timedelta
from pathlib import Path
import yfinance as yf

JST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
MASTER_PATH = ROOT / "data" / "master.json"
SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"


def judge_status(price: float, targets: dict) -> dict:
  if price <= targets["climax"]:
    return {"code": "CLIMAX", "label": "🚨 ③セリクラ点灯（防衛資金解禁枠）"}
  if price <= targets["core"]:
    return {"code": "CORE", "label": "🟠 ②本命圏内（信用投げ拾い）"}
 drop_pct = ((targets["probe"] - price) / price) * 100
return {"code": "WAIT", "label": f"待機（打診まで {drop_pct:.1f}%）"}
  gap_pct = ((price - targets["probe"]) / targets["probe"]) * 100
  return {"code": "WAIT", "label": f"待機（打診まで -{gap_pct:.1f}%）"}


def fetch_quote(yf_symbol: str, prev_entry: dict | None):
  try:
    hist = yf.Ticker(yf_symbol).history(period="10d", interval="1d")
    closes = [round(float(v), 2) for v in hist["Close"].dropna().tolist()]
    if len(closes) < 2:
      return prev_entry
    last_price = closes[-1]
    prev_close = closes[-2]
    change_pct = round(((last_price - prev_close) / prev_close) * 100, 2)
    return {
        "price": last_price,
        "prevClose": prev_close,
        "changePct": change_pct,
        "sparkline": closes[-7:],
    }
  except Exception:
    return prev_entry


def main():
  master = json.loads(MASTER_PATH.read_text(encoding="utf-8"))
  prev = {"us": {}, "jp": {}}
  if SNAPSHOT_PATH.exists():
    try:
      prev = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    except Exception:
      pass

  us_data = {}
  for item in master["usMacroBar"]:
    sym = item["symbol"]
    q = fetch_quote(item["yfSymbol"], prev.get("us", {}).get(sym))
    if q:
      us_data[sym] = q

  jp_data = {}
  for item in master["jpTargets"]:
    code = item["code"]
    q = fetch_quote(item["yfSymbol"], prev.get("jp", {}).get(code))
    if q:
      q["status"] = judge_status(q["price"], item["targets"])
      q["sinceBasePct"] = round(
          ((q["price"] - item["basePrice"]) / item["basePrice"]) * 100, 2
      )
      jp_data[code] = q

  # レジーム簡易判定（FERGとNEMの方向対比）
  ferg_chg = us_data.get("FERG", {}).get("changePct", 0)
  nem_chg = us_data.get("NEM", {}).get("changePct", 0)
  if nem_chg > 0.8 and ferg_chg < 0:
    regime = "通貨防衛・リスク回避優位（NEM買 / FERG軟調）"
  elif ferg_chg > 0.8 and nem_chg <= 0:
    regime = "実体インフラ・建設需要優位（FERG買）"
  elif ferg_chg < -1.0 and nem_chg < -1.0:
    regime = "換金売り警戒（実体・金ともに下落＝流動性収縮注意）"
  else:
    regime = "均衡・様子見推移（指値網を維持して待機）"

  snapshot = {
      "updatedAt": datetime.now(JST).strftime("%Y-%m-%d %H:%M JST"),
      "regimeSummary": regime,
      "us": us_data,
      "jp": jp_data,
  }
  SNAPSHOT_PATH.write_text(
      json.dumps(snapshot, ensure_ascii=False, indent=2), encoding="utf-8"
  )


if __name__ == "__main__":
  main()

