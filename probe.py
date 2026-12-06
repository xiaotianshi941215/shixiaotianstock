import json, time, urllib.request, urllib.error

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")

def get(url, ref=None, gbk=False, timeout=25):
    h = {"User-Agent": UA}
    if ref:
        h["Referer"] = ref
    t0 = time.time()
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout)
        raw = r.read()
        txt = raw.decode("gbk" if gbk else "utf-8", "ignore")
        return {"ok": True, "code": r.status, "bytes": len(raw),
                "ms": int((time.time() - t0) * 1000), "len": len(txt),
                "head": " ".join(txt[:180].split())}
    except urllib.error.HTTPError as e:
        return {"ok": False, "code": e.code, "err": str(e)[:140]}
    except Exception as e:
        return {"ok": False, "code": None, "err": type(e).__name__ + ": " + str(e)[:140]}

def tx_quote(txt):
    try:
        f = txt[txt.find('"') + 1:].split("~")
        return {"name": f[1], "price": f[3], "prev": f[4],
                "bid1_price": f[9], "ask1_price": f[19], "fields": len(f)}
    except Exception as e:
        return {"parse_err": str(e)[:60]}

def tx_kline(txt):
    try:
        d = json.loads(txt)["data"]["sz399006"]
        k = d.get("qfqday") or d.get("day") or []
        return {"bars": len(k), "last": k[-1][:5] if k else None}
    except Exception as e:
        return {"parse_err": str(e)[:60]}

def ths_line(txt):
    try:
        d = json.loads(txt[txt.find("(") + 1:txt.rfind(")")])
        return {"date": d.get("date"), "total": d.get("total"),
                "keys": list(d.keys())[:9]}
    except Exception as e:
        return {"parse_err": str(e)[:60]}

def sge_table(txt):
    return {"rows": txt.count("<tr"), "col_th": txt.count("<th"),
            "has_year": ("2026" in txt)}

targets = {
    "ip_echo":       ("http://ip-api.com/json/?fields=query,country,isp", None, False, None),
    "tencent_spot":  ("https://qt.gtimg.cn/q=sz159915", "https://gu.qq.com/", True, tx_quote),
    "tencent_kline": ("https://web.ifzq.gtimg.cn/appstock/app/fqkline/get"
                      "?param=sz399006,day,,,20,qfq", "https://gu.qq.com/", False, tx_kline),
    "ths_board_k":   ("https://d.10jqka.com.cn/v6/line/48_881101/01/last.js",
                      "https://q.10jqka.com.cn/", False, ths_line),
    "sge_daily":     ("https://www.sge.com.cn/sjzx/quotation_daily_new?start_date=&end_date=",
                      "https://www.sge.com.cn/", False, sge_table),
}

out = {}
for k, (u, ref, gbk, fn) in targets.items():
    r = get(u, ref, gbk)
    if r.get("ok") and fn:
        try:
            r["parsed"] = fn(r.get("head") if fn is tx_quote or fn is sge_table
                             else get(u, ref, gbk).get("head", ""))
        except Exception:
            pass
    out[k] = r

# 再用完整响应补一次解析（head 只有 180 字，不够解析）
for k, fn in [("tencent_spot", None), ("tencent_kline", None)]:
    pass

out["_run"] = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
with open("probe_result.json", "w", encoding="utf-8") as f:
    json.dump(out, f, ensure_ascii=False, indent=1)
print(json.dumps(out, ensure_ascii=False, indent=1)[:3000])
