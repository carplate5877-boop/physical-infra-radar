import json
import os
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional, Tuple
import yfinance as yf

JST = timezone(timedelta(hours=9), name="JST")
ROOT = Path(__file__).resolve().parent.parent
MASTER_PATH = ROOT / "data" / "master.json"
SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"
HISTORY_PATH = ROOT / "data" / "history.json"


def load_json_safe(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return default


def atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        with open(tmp_path, "r", encoding="utf-8") as f:
            json.loads(f.read())
        os.replace(tmp_path, path)
    except Exception:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
        raise


def judge_status(price: float, targets: dict) -> dict:
    if price <= targets["climax"]:
        return {"code": "CLIMAX", "label": "🚨 ③セリクラ点灯（防衛資金解禁枠）"}
    if price <= targets["core"]:
        return {"code": "CORE", "label": "🟠 ②本命圏内（信用投げ拾い）"}
    if price <= targets["probe"]:
        return {"code": "PROBE", "label": "🟡 ①打診圏内（1株分割開始）"}
    drop_pct = ((targets["probe"] - price) / price) * 100
    return {"code": "WAIT", "label": f"待機（打診まで {drop_pct:.1f}%）"}


def judge_regime(us_data: dict) -> str:
    """不感帯（±0.8% / -1.0%）を設けて微細なノイズでの誤点灯を防ぐ"""
    ferg = us_data.get("FERG", {}).get("changePct")
    nem = us_data.get("NEM", {}).get("changePct")
    if ferg is None or nem is None:
        return "判定データ不足（待機）"
    if ferg < -1.0 and nem < -1.0:
        return "🚨 全面換金売り警戒（現金温存・セリクラ待機）"
    if ferg >= 0.8 and nem <= -0.8:
        return "🟢 実物インフラ優位（リスクオン・設備投資継続）"
    if nem >= 0.8 and ferg <= -0.8:
        return "🟡 金鉱・防衛優位（信用収縮・スタグフレーション警戒）"
    if ferg >= 0.8 and nem >= 0.8:
        return "🟠 インフレ同時高（実物・資源ともに資金流入）"
    return "⚖️ 均衡・様子見推移（ノイズ圏内）"


def fetch_quote(yf_symbol: str, prev_entry: Optional[dict]) -> Tuple[Optional[dict], bool]:
    try:
        hist = yf.Ticker(yf_symbol).history(period="10d", interval="1d")
        series = hist["Close"].dropna()
        if len(series) < 2:
            return prev_entry, True
        closes = [round(float(v), 2) for v in series.tolist()]
        last_price = closes[-1]
        prev_close = closes[-2]
        change_pct = round(((last_price - prev_close) / prev_close) * 100, 2)
        last_trade_date = series.index[-1].strftime("%Y-%m-%d")
        return {
            "price": last_price,
            "prevClose": prev_close,
            "changePct": change_pct,
            "sparkline": closes[-7:],
            "lastTradeDate": last_trade_date,
        }, False
    except Exception:
        return prev_entry, True


def latest_trade_date(section: dict) -> Optional[str]:
    dates = [
        v.get("lastTradeDate")
        for v in section.values()
        if isinstance(v, dict) and v.get("lastTradeDate")
    ]
    return max(dates) if dates else None


def main() -> None:
    now = datetime.now(JST)
    now_iso = now.isoformat(timespec="seconds")
    disp_jst = now.strftime("%Y-%m-%d %H:%M JST")

    master = json.loads(MASTER_PATH.read_text(encoding="utf-8"))
    prev = load_json_safe(SNAPSHOT_PATH, {"us": {}, "jp": {}, "transitions": []})
    prev_us = prev.get("us", {})
    prev_jp = prev.get("jp", {})

    partial_failure = False
    us_data = {}
    for item in master["usMacroBar"]:
        sym = item["symbol"]
        q, failed = fetch_quote(item["yfSymbol"], prev_us.get(sym))
        if failed:
            partial_failure = True
        if q:
            us_data[sym] = q

    jp_data = {}
    new_transitions = []
    for item in master["jpTargets"]:
        code = item["code"]
        prev_entry = prev_jp.get(code)
        q, failed = fetch_quote(item["yfSymbol"], prev_entry)
        if failed:
            partial_failure = True
        if q:
            curr_status = judge_status(q["price"], item["targets"])
            prev_code = (prev_entry or {}).get("status", {}).get("code")
            q["status"] = curr_status
            q["prevStatusCode"] = prev_code
            q["sinceBasePct"] = round(
                ((q["price"] - item["basePrice"]) / item["basePrice"]) * 100, 1
            )
            jp_data[code] = q

            if prev_code is not None and prev_code != curr_status["code"]:
                new_transitions.append({
                    "at": now_iso,
                    "market": "jp",
                    "symbol": code,
                    "name": item.get("name", code),
                    "from": prev_code,
                    "to": curr_status["code"],
                    "price": q["price"],
                    "lastTradeDate": q.get("lastTradeDate"),
                })

    if new_transitions or not HISTORY_PATH.exists():
        history = load_json_safe(HISTORY_PATH, {"schemaVersion": "1.0", "transitions": []})
        if new_transitions:
            history.setdefault("transitions", []).extend(new_transitions)
        history["updatedAt"] = now_iso
        atomic_write_json(HISTORY_PATH, history)

    merged_transitions = list(prev.get("transitions", [])) + new_transitions

    payload = {
        "schemaVersion": "1.2",
        "updatedAt": now_iso,
        "updatedAtDisplay": disp_jst,
        "partialFailure": partial_failure,
        "marketTradeDates": {
            "us": latest_trade_date(us_data),
            "jp": latest_trade_date(jp_data),
        },
        "regimeSummary": judge_regime(us_data),
        "us": us_data,
        "jp": jp_data,
        "transitions": merged_transitions[-50:],
    }

    atomic_write_json(SNAPSHOT_PATH, payload)


if __name__ == "__main__":
    main()
