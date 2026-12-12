#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""临时探针 v3：验证同花顺「指数日K」是否可用（用于替换腾讯）。
只打印结果，不写任何数据。"""
import json
import re
import time
import urllib.request

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
THS = "https://d.10jqka.com.cn/v6/line/%s/01/last.js"
REF = "https://q.10jqka.com.cn/"

# 候选：同花顺指数代码写法
CASES = ["1A0001", "399001", "399006", "000688", "1B0300", "48_881121"]

for code in CASES:
    t0 = time.time()
    url = THS % code
    try:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Referer": REF})
        with urllib.request.urlopen(req, timeout=20) as r:
            raw = r.read()
    except Exception as e:
        print("[FAIL] %-10s %s: %s" % (code, type(e).__name__, e))
        continue
    txt = raw.decode("utf-8", "ignore")
    m = re.search(r"\((\{.*\})\)\s*;?\s*$", txt, re.S)
    if not m:
        print("[NOPARSE] %-10s head=%s" % (code, txt[:80]))
        continue
    try:
        d = json.loads(m.group(1))
    except Exception as e:
        print("[BADJSON] %-10s %s" % (code, e))
        continue
    price = d.get("price") or ""
    n = len(str(price).split(",")) if price else 0
    dates = (d.get("dates") or "")
    print("[OK  ] %-10s %4dms series=%d  name=%s  lastdate=%s  lastclose=%s"
          % (code, (time.time() - t0) * 1000, n, d.get("name"),
             str(dates).split(",")[-1], str(price).split(",")[-1]))

print("PROBE3_DONE")
