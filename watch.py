"""台南民生路停車場充電站空樁監看（GitHub Actions 用）

每隔 INTERVAL 秒向交通部 TDX 讀一次各充電槍即時狀態，空樁數有變化時用 Bark 推播到 iPhone（沒設定 Bark 或送失敗時改用 ntfy）。
只用 Python 標準函式庫。

環境變數（secrets）：
  TDX_CLIENT_ID / TDX_CLIENT_SECRET  TDX 會員中心的 API 金鑰
  BARK_KEY                           Bark App 裡的裝置金鑰（推播主要管道）
  NTFY_TOPIC                         （可不填）備用的 ntfy 主題名稱，預設 DEFAULT_TOPIC
其他設定（可不填）：
  EV_CITY=Tainan  EV_STATION=92400670-S0001  EV_NAME=民生路停車場
  EV_START=7  EV_END=12  （台北時間，整點）  EV_INTERVAL=900（秒）

用法：
  python3 watch.py            # 監看到 EV_END 為止
  python3 watch.py --test     # 讀一次並送一則測試通知（確認設定用）
  python3 watch.py --parse FILE  # 解析存好的 TDX 回應，不連網
"""
import gzip
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Taipei")
TOKEN_URL = "https://tdx.transportdata.tw/auth/realms/TDXConnect/protocol/openid-connect/token"
API = "https://tdx.transportdata.tw/api/basic/v1/EV/ConnectorLiveStatus/City/{city}"

CITY = os.environ.get("EV_CITY") or "Tainan"
STATION = os.environ.get("EV_STATION") or "92400670-S0001"
NAME = os.environ.get("EV_NAME") or "民生路停車場"
START = int(os.environ.get("EV_START") or 7)
END = int(os.environ.get("EV_END") or 12)
INTERVAL = int(os.environ.get("EV_INTERVAL") or 900)

# ConnectorStatus（TDX 文件）：1 可使用閒置、2 佔用或充電中、3 異常故障
FREE, BUSY, BROKEN = 1, 2, 3
STALE_MIN = 15  # 資料超過幾分鐘沒更新就在通知裡註明
DEFAULT_TOPIC = "ev-minsheng-970c4b4e88b6bcaf"  # 手機 ntfy App 訂閱這個名稱


def log(*a):
    print(datetime.now(TZ).strftime("%H:%M:%S"), *a, flush=True)


def http(url, data=None, headers=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=headers or {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        body = r.read()
        if r.headers.get("Content-Encoding") == "gzip":
            body = gzip.decompress(body)
        return body


class TDX:
    def __init__(self):
        self.cid = os.environ.get("TDX_CLIENT_ID", "")
        self.secret = os.environ.get("TDX_CLIENT_SECRET", "")
        self.token, self.exp = None, 0.0

    def auth(self):
        if not (self.cid and self.secret):
            return {}
        if not self.token or time.time() > self.exp:
            body = urllib.parse.urlencode({
                "grant_type": "client_credentials",
                "client_id": self.cid,
                "client_secret": self.secret,
            }).encode()
            j = json.loads(http(TOKEN_URL, body, {"Content-Type": "application/x-www-form-urlencoded"}))
            self.token = j["access_token"]
            self.exp = time.time() + int(j.get("expires_in", 86400)) - 600
        return {"Authorization": "Bearer " + self.token}

    def fetch(self):
        q = urllib.parse.urlencode({"$format": "JSON", "$filter": f"StationID eq '{STATION}'"})
        url = API.format(city=CITY) + "?" + q
        waits = [10, 30]  # TDX 偶爾回 502/503，等一下再試，最多試 3 次
        while True:
            h = {"Accept-Encoding": "gzip", **self.auth()}
            try:
                return json.loads(http(url, headers=h))
            except urllib.error.HTTPError as e:
                if e.code == 401 and self.token:  # token 失效：清掉重拿
                    self.token = None
                    h.update(self.auth())
                    return json.loads(http(url, headers=h))
                if e.code not in (429, 500, 502, 503, 504) or not waits:
                    raise
                err = e
            except (urllib.error.URLError, TimeoutError) as e:
                if not waits:
                    raise
                err = e
            w = waits.pop(0)
            log(f"TDX 讀取失敗（{err}），{w} 秒後重試")
            time.sleep(w)


def parse(doc, now=None):
    """回傳 {'free': [槍號], 'busy': [...], 'broken': [...], 'total': n, 'updated': datetime|None}"""
    rows = [r for r in doc.get("LiveStatuses", []) if r.get("StationID") == STATION]
    out = {"free": [], "busy": [], "broken": [], "total": len(rows), "updated": None}
    for r in sorted(rows, key=lambda r: r.get("ConnectorID") or r.get("ChargingPointID") or ""):
        no = int((r.get("ConnectorID") or r.get("ChargingPointID") or "0").rsplit("C", 1)[-1].rsplit("P", 1)[-1] or 0)
        st = r.get("ConnectorStatus")
        (out["free"] if st == FREE else out["broken"] if st == BROKEN else out["busy"]).append(no)
        t = r.get("LastUpdateTime")
        if t:
            t = datetime.fromisoformat(t).astimezone(TZ)
            out["updated"] = max(out["updated"], t) if out["updated"] else t
    return out


def describe(s, now=None):
    now = now or datetime.now(TZ)
    parts = [f"{len(s['free'])}/{s['total']} 支可用"]
    if s["free"]:
        parts.append("空的是 " + "、".join(f"{n} 號" for n in s["free"]))
    if s["broken"]:
        parts.append("故障 " + "、".join(f"{n} 號" for n in s["broken"]))
    if s["updated"]:
        txt = "資料時間 " + s["updated"].strftime("%H:%M")
        if now - s["updated"] > timedelta(minutes=STALE_MIN):
            txt += "（已超過 %d 分鐘沒更新，可能不準）" % STALE_MIN
        parts.append(txt)
    return "，".join(parts)


def decide(prev, cur):
    """prev: 上一次空樁數（None = 今天第一次讀）；回傳 (標題, 優先度) 或 None"""
    if cur >= 1 and (prev is None or prev == 0):
        return (f"{NAME}有空樁了（{cur} 支）", 4)
    if prev is not None and prev >= 1 and cur >= 1 and cur != prev:
        return (f"{NAME}空樁變成 {cur} 支", 3)
    if prev is not None and prev >= 1 and cur == 0:
        return (f"{NAME}空樁被用走了", 2)
    return None


BARK_URL = "https://api.day.app/push"
BARK_LEVEL = {4: "timeSensitive"}  # 有空樁：可穿透專注模式；其他用一般通知


def bark(title, msg, prio):
    key = os.environ.get("BARK_KEY", "").strip()
    if not key:
        return False
    body = json.dumps({"device_key": key, "title": title, "body": msg,
                       "level": BARK_LEVEL.get(prio, "active"),
                       "group": "充電樁", "sound": "minuet" if prio >= 4 else "bell"}).encode()
    try:
        r = json.loads(http(BARK_URL, body, {"Content-Type": "application/json; charset=utf-8"}))
    except Exception as e:
        log("Bark 推播失敗：", e)
        return False
    if r.get("code") != 200:
        log("Bark 推播失敗：", r)
        return False
    return True


def ntfy(title, msg, prio, tags):
    topic = os.environ.get("NTFY_TOPIC") or DEFAULT_TOPIC
    if not topic:
        return False
    body = json.dumps({"topic": topic, "title": title, "message": msg,
                       "priority": prio, "tags": list(tags)}).encode()
    try:
        http("https://ntfy.sh/", body, {"Content-Type": "application/json"})
        return True
    except Exception as e:
        log("ntfy 推播失敗：", e)
        return False


def notify(title, msg, prio=3, tags=("electric_plug",)):
    """先用 Bark；沒設定或失敗時改用 ntfy。推播失敗不讓監看停掉，回傳用了哪個管道。"""
    log("通知：", title, "|", msg)
    if bark(title, msg, prio):
        log("已用 Bark 送出")
        return "bark"
    if ntfy(title, msg, prio, tags):
        log("已用 ntfy 送出")
        return "ntfy"
    log("推播都失敗，只印出")
    return None


def window_today(now):
    start = now.replace(hour=START, minute=0, second=0, microsecond=0)
    end = now.replace(hour=END, minute=0, second=0, microsecond=0)
    return start, end


def run():
    tdx = TDX()
    if not (tdx.cid and tdx.secret):
        log("沒有設定 TDX_CLIENT_ID / TDX_CLIENT_SECRET，不監看（訪客模式只限瀏覽器）")
        return
    now = datetime.now(TZ)
    if now.weekday() >= 5:
        log("今天是週末，不監看（只在週一到週五）")
        return
    start, end = window_today(now)
    if now >= end:
        log(f"已過 {END}:00，今天不監看")
        return
    if start - now > timedelta(minutes=30):
        log(f"離 {START}:00 還太早，結束（避免整晚佔用 runner）")
        return
    if now < start:
        log(f"等到 {START}:00 開始")
        time.sleep((start - now).total_seconds())

    prev, fails, warned = None, 0, False
    while datetime.now(TZ) < end:
        t0 = time.time()
        try:
            s = parse(tdx.fetch())
            if s["total"] == 0:
                raise RuntimeError("回應裡沒有這個站的資料")
            fails, warned = 0, False
            cur = len(s["free"])
            msg = describe(s)
            log(msg)
            d = decide(prev, cur)
            if d:
                notify(d[0], msg, d[1])
            prev = cur
        except Exception as e:
            fails += 1
            log("讀取失敗：", repr(e))
            if fails >= 3 and not warned:
                notify(f"{NAME}監看讀不到資料", f"TDX 連續 {fails} 次失敗：{e}", 3, ("warning",))
                warned = True
        left = end.timestamp() - time.time()
        if left <= 0:
            break
        time.sleep(max(1, min(INTERVAL - (time.time() - t0), left)))
    log("監看結束")


def main(argv):
    if len(argv) >= 2 and argv[0] == "--parse":
        with open(argv[1], encoding="utf-8") as f:
            s = parse(json.load(f))
        print(describe(s))
        return
    if argv[:1] == ["--test"]:
        tdx = TDX()
        if not (tdx.cid and tdx.secret):
            notify(f"{NAME}監看測試", "還沒設定 TDX 金鑰（TDX_CLIENT_ID / TDX_CLIENT_SECRET），推播是通的", 3)
            return
        try:
            s = parse(tdx.fetch())
            if not s["total"]:
                raise RuntimeError("TDX 有回應，但裡面沒有這個站的資料")
        except Exception as e:
            notify(f"{NAME}監看測試", f"推播是通的，但這次 TDX 讀取失敗：{e}", 3)
            raise
        notify(f"{NAME}監看測試", describe(s), 3)
        return
    run()


if __name__ == "__main__":
    main(sys.argv[1:])
