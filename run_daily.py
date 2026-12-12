#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
每日方向生成（在 GitHub Actions 上跑，不依赖任何个人电脑）
数据源：同花顺板块日K（48_/33_ 前缀）+ 腾讯指数日K
产出：板块强度排名 → 方向清单（含触发/失效条件）→ 写云表 wb_daily + 仓库 data/daily.json

只做确定性计算，不接 LLM：同输入同输出。
"""
import datetime as _dt
import json
import os
import re
import sys
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed

# 本机（国内 IP）跑时东财 push2delay 常无响应，且本机拿不全 451 个板块，
# 所以本机只跑同花顺部分（方向清单本身就来自同花顺），东财快照留给 GitHub。
SKIP_EM = ("--no-em" in sys.argv) or (os.environ.get("WB_NO_EM") == "1")

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
THS = "https://d.10jqka.com.cn/v6/line/%s/01/last.js"
TXK = "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get?param=%s,day,,,%d,qfq"

# 东财快照：与页面浏览器端同一供应商、同一套 BK 代码与名称。
# push2his（历史日K）对海外 IP 直接断连，所以这里只取快照；历史靠云表逐日累积。
EM_HOSTS = ["push2.eastmoney.com", "push2delay.eastmoney.com"]
EM_FIELDS = "f12,f14,f3,f6,f62,f104,f105,f124"
EM_BOARDS = ["m:90+t:2", "m:90+t:3"]
EM_IDX = "1.000001,0.399001,0.399006,1.000688"

CLOUD = "https://astock-research-hub-57543.app.workbuddy.host/.cloud/database/rest"
PUBKEY = "wbpk_7tkk4Jfq5C7nvlc0gx825e_ruaERHstlhZ34F4gq17yrvxlFaq4lXYG"
INGEST_KEY = os.environ.get("WB_INGEST_KEY", "")

INDEXES = [
    ("sh000001", "上证指数"),
    ("sz399001", "深证成指"),
    ("sz399006", "创业板指"),
    ("sh000688", "科创50"),
]


def fetch(url, ref=None, timeout=20, retries=2):
    for i in range(retries + 1):
        try:
            h = {"User-Agent": UA}
            if ref:
                h["Referer"] = ref
            return urllib.request.urlopen(
                urllib.request.Request(url, headers=h), timeout=timeout).read()
        except Exception:
            if i == retries:
                return None
            time.sleep(1 + i)
    return None


def ths_series(code):
    """板块日K -> [(date, close), ...]"""
    sym = ("48_" if str(code).startswith("8") else "33_") + str(code)
    raw = fetch(THS % sym, "https://q.10jqka.com.cn/")
    if not raw:
        return None
    txt = raw.decode("utf-8", "ignore")
    m = re.search(r"\((\{.*\})\)\s*;?\s*$", txt, re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(1))
    except Exception:
        return None
    out = []
    for row in (d.get("data") or "").split(";"):
        f = row.split(",")
        if len(f) < 5:
            continue
        try:
            out.append((f[0], float(f[4])))
        except ValueError:
            continue
    return out if len(out) >= 6 else None


def tx_series(sym, n=40):
    raw = fetch(TXK % (sym, n), "https://gu.qq.com/")
    if not raw:
        return None
    try:
        j = json.loads(raw.decode("utf-8", "ignore"))
        d = j["data"][sym]
        k = d.get("qfqday") or d.get("day") or []
        return [(r[0], float(r[2])) for r in k if len(r) >= 3]
    except Exception:
        return None


def em_get(path, timeout=15):
    """按域名顺序尝试：push2 对海外开放，push2his 不开放。"""
    for host in EM_HOSTS:
        raw = fetch("https://" + host + path, "https://quote.eastmoney.com/",
                    timeout=timeout, retries=0)
        if raw:
            try:
                return json.loads(raw.decode("utf-8", "ignore"))
            except Exception:
                continue
    return None


def em_get(path, timeout=15):
    """按域名顺序尝试：push2 对海外开放，push2his 不开放。
    东财对高频请求会直接断连（实测连跑几次就被限流），所以失败要退避重试。"""
    last = ""
    for attempt in range(3):
        for host in EM_HOSTS:
            raw = fetch("https://" + host + path, "https://quote.eastmoney.com/",
                        timeout=timeout, retries=0)
            if not raw:
                last = host + ":无响应"
                continue
            try:
                return json.loads(raw.decode("utf-8", "ignore"))
            except Exception as e:
                last = host + ":" + type(e).__name__
        if attempt < 2:
            time.sleep(3 + attempt * 3)
    if last:
        print("[EM] 抓取失败 " + last + " | " + path[:70])
    return None


def em_page(fs, pn, pz=600):
    q = ("/api/qt/clist/get?pn=%d&pz=%d&po=1&np=1&fltt=2&invt=2&fid=f3"
         "&fs=" % (pn, pz) + fs.replace(":", "%3A").replace("+", "%2B") +
         "&fields=" + EM_FIELDS)
    d = em_get(q)
    if not d:
        return [], 0
    data = d.get("data") or {}
    diff = data.get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    return diff, int(data.get("total") or 0)


def em_boards():
    """顺序翻页拉全 行业 + 概念 快照，返回 (list, 行情日)。
    东财对单页返回条数有硬上限（实测 pz=600 仍只回 200 条），必须按 pn 翻页。"""
    out, ts, seen = [], 0, set()
    for fs in EM_BOARDS:
        pn, total, got, miss = 1, 0, 0, 0
        while pn <= 8:
            diff, total = em_page(fs, pn)
            if not diff:
                # 被限流时不要直接放弃：等一会重试同一页，连续两次空页才停
                if miss < 2:
                    miss += 1
                    print("[EM] %s pn=%d 空页，等待 10s 重试（%d/2）" % (fs, pn, miss))
                    time.sleep(10)
                    continue
                print("[EM] %s pn=%d 空页（total=%s acc=%d），停止" % (fs, pn, total, got))
                break
            for x in diff:
                try:
                    code = str(x.get("f12") or "")
                    name = str(x.get("f14") or "")
                    raw_chg = x.get("f3")
                    if not code.startswith("BK") or not name or code in seen:
                        continue
                    if str(raw_chg) in ("-", "", "None"):
                        continue
                    seen.add(code)
                    amt, mf = x.get("f6"), x.get("f62")
                    out.append([
                        code, name, round(float(raw_chg), 2),
                        round(float(amt) / 1e8, 2) if str(amt) not in ("-", "", "None") else None,
                        round(float(mf) / 1e8, 3) if str(mf) not in ("-", "", "None") else None,
                        x.get("f104"), x.get("f105"),
                    ])
                    t = x.get("f124")
                    if t and int(t) > ts:
                        ts = int(t)
                except Exception:
                    continue
            got += len(diff)
            print("[EM] %s pn=%d rows=%d total=%s acc=%d" % (fs, pn, len(diff), total, got))
            # 注意：东财每页实际返回条数会被服务端压到 100，不能拿"当前页条数"当终止条件，
            # 只认 total 或空页。
            if total and got >= total:
                break
            miss = 0
            pn += 1
            time.sleep(5)
    day = ""
    if ts:
        day = (_dt.datetime.utcfromtimestamp(ts) + _dt.timedelta(hours=8)).strftime("%Y-%m-%d")
    return out, day


def em_indices():
    """指数当日快照（与页面同源同字段）。"""
    q = "/api/qt/ulist.np/get?fltt=2&secids=" + EM_IDX + "&fields=f2,f3,f12,f14,f124"
    d = em_get(q)
    rows = []
    if not d:
        return rows
    diff = (d.get("data") or {}).get("diff") or []
    if isinstance(diff, dict):
        diff = list(diff.values())
    for x in diff:
        try:
            rows.append({
                "code": str(x.get("f12") or ""),
                "name": str(x.get("f14") or ""),
                "close": round(float(x.get("f2")), 2) if str(x.get("f2")) not in ("-", "") else None,
                "chg": round(float(x.get("f3")), 2) if str(x.get("f3")) not in ("-", "") else None,
            })
        except Exception:
            continue
    return rows


def metrics(cl):
    c = [x[1] for x in cl]
    if len(c) < 6 or not c[-2]:
        return None
    chg = (c[-1] / c[-2] - 1) * 100
    d5 = (c[-1] / c[-6] - 1) * 100
    d20 = (c[-1] / c[-21] - 1) * 100 if len(c) >= 21 else None
    ma5 = sum(c[-5:]) / 5
    ma20 = sum(c[-20:]) / 20 if len(c) >= 20 else None
    hi20 = max(c[-20:]) if len(c) >= 20 else max(c)
    lo20 = min(c[-20:]) if len(c) >= 20 else min(c)
    return {
        "date": cl[-1][0],
        "close": round(c[-1], 2),
        "chg": round(chg, 2),
        "d5": round(d5, 2),
        "d20": (round(d20, 2) if d20 is not None else None),
        "ma5": round(ma5, 2),
        "ma20": (round(ma20, 2) if ma20 is not None else None),
        "newhigh20": c[-1] >= hi20 - 1e-9,
        # 位置：收盘在 20 日区间的位置，0=最低 1=最高
        "pos20": round((c[-1] - lo20) / (hi20 - lo20), 3) if hi20 > lo20 else 1.0,
    }


def score_of(m):
    s = 0.5 * m["chg"] + 0.3 * m["d5"] + 0.2 * (m["d20"] or 0.0)
    if m["newhigh20"]:
        s += 1.5
    s += (m["pos20"] - 0.5) * 2.0
    return round(s, 3)


def build_directions(rows, latest):
    good = [r for r in rows if r["chg"] > 0 and (r["d5"] or 0) > 0 and r["close"] > r["ma5"]]
    good.sort(key=lambda r: r["score"], reverse=True)
    tops = good[:5]

    out = []
    for r in tops:
        state = "创新高" if r["newhigh20"] else ("强势" if r["pos20"] >= 0.7 else "反弹")
        out.append({
            "name": r["name"],
            "code": r["code"],
            "kind": r["kind"],
            "chg": r["chg"],
            "d5": r["d5"],
            "d20": r["d20"],
            "score": r["score"],
            "state": state,
            "close": r["close"],
            "trigger": "次日收盘站上 %.2f（今收 +1%%）" % (r["close"] * 1.01),
            "invalidate": "收盘跌破 5 日均线 %.2f" % r["ma5"],
            "why": "当日 %+.2f%% · 5日 %+.2f%% · 20日 %s · 20日区间位置 %.0f%%"
                   % (r["chg"], r["d5"], ("%+.2f%%" % r["d20"]) if r["d20"] is not None else "样本不足",
                      r["pos20"] * 100),
        })

    if not out:
        reason = "全市场板块今日无「涨 + 5日为正 + 站上5日线」同时满足者"
        return [], reason
    if len(out) < 3:
        reason = "仅 %d 个板块同时满足三条件，方向稀薄，不宜分散" % len(out)
    else:
        reason = "三条件（当日涨 / 5日为正 / 站上5日线）同时满足且强度前 %d" % len(out)
    return out, reason


def main():
    root = os.path.dirname(os.path.abspath(__file__))
    with open(os.path.join(root, "universe.json"), encoding="utf-8") as f:
        uni = json.load(f)

    rows, fails = [], 0
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = {ex.submit(ths_series, b["c"]): b for b in uni}
        for fu in as_completed(futs):
            b = futs[fu]
            try:
                cl = fu.result()
            except Exception:
                cl = None
            if not cl:
                fails += 1
                continue
            m = metrics(cl)
            if not m:
                fails += 1
                continue
            rows.append({"name": b["n"], "code": b["c"], "kind": b["k"], **m,
                         "score": score_of(m)})

    # 东财全量快照：与页面实时同源。放在日期闸门之前，任何一天都能从日志确认连通性；
    # 真正写库仍受闸门约束（非交易日不落库）。
    try:
        if SKIP_EM:
            print("[EM] 本机模式，跳过东财快照（东财由 GitHub Actions 负责）")
            em_list, em_day, em_idx = [], "", []
        else:
            em_list, em_day = em_boards()
            em_idx = em_indices()
    except Exception as e:
        print("[WARN] 东财快照失败:", type(e).__name__, str(e)[:120])
        em_list, em_day, em_idx = [], "", []
    print("[EM] boards=%d day=%s indices=%d" % (len(em_list), em_day or "-", len(em_idx)))

    latest = max((r["date"] for r in rows), default="")
    # 数据日校验：抓到的最新K线日必须是"今天（北京时间）"才写云表。
    # 若把定时提前到 15:05，板块日K往往还没定稿，latest 仍是上一交易日——
    # 此时直接跳过写入，绝不把昨天的数据冒充今天的方向（周末同理）。
    import datetime as _dt
    bj_today = (_dt.datetime.utcnow() + _dt.timedelta(hours=8)).strftime("%Y-%m-%d")
    if latest and latest != bj_today:
        print("[SKIP] 板块日K最新日=%s ≠ 北京今日=%s（数据未定稿/非交易日），跳过写云表"
              % (latest, bj_today))
        return 0
    rows = [r for r in rows if r["date"] == latest]
    rows.sort(key=lambda r: r["score"], reverse=True)

    idx = {}
    for sym, name in INDEXES:
        cl = tx_series(sym)
        if not cl:
            idx[name] = None
            continue
        c = [x[1] for x in cl]
        idx[name] = {
            "date": cl[-1][0],
            "close": round(c[-1], 2),
            "chg": round((c[-1] / c[-2] - 1) * 100, 2) if len(c) >= 2 else None,
            "d5": round((c[-1] / c[-6] - 1) * 100, 2) if len(c) >= 6 else None,
            "d20": round((c[-1] / c[-21] - 1) * 100, 2) if len(c) >= 21 else None,
        }

    dirs, reason = build_directions(rows, latest)
    up = len([r for r in rows if r["chg"] > 0])
    above = len([r for r in rows if r["close"] > r["ma5"]])

    # 只有抓全才落库：东财会限流，半成品（如只有 300/1072）写进去会让日后切换口径失真。
    em_full = len(em_list) >= 900
    if em_list and not em_full:
        print("[EM] 只拿到 %d/约1072，判定为限流半成品，本次不写入云表" % len(em_list))

    payload = {
        "date": latest,
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "machine": "github-actions",
        "coverage": {"ok": len(rows), "fail": fails, "universe": len(uni)},
        "breadth": {"up": up, "down": len(rows) - up, "above_ma5": above,
                    "total": len(rows)},
        "indices": idx,
        "directions": dirs,
        "direction_note": reason,
        "top_strength": [{"name": r["name"], "code": r["code"], "chg": r["chg"],
                          "d5": r["d5"], "d20": r["d20"], "score": r["score"],
                          "state": ("创新高" if r["newhigh20"] else "趋势")}
                         for r in rows[:15]],
        "em": ({
            "src": "eastmoney-push2",
            "date": em_day,
            "count": len(em_list),
            "fields": ["code", "name", "chg", "amount_yi", "mainflow_yi", "up", "down"],
            "list": em_list,
            "indices": em_idx,
        } if em_full else None),
        "weakest": [{"name": r["name"], "code": r["code"], "chg": r["chg"],
                     "d5": r["d5"]} for r in rows[-8:]],
    }

    os.makedirs(os.path.join(root, "data"), exist_ok=True)
    with open(os.path.join(root, "data", "daily.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)

    print("date=%s coverage=%d/%d breadth=%d/%d directions=%d"
          % (latest, len(rows), len(uni), up, len(rows), len(dirs)))

    if not INGEST_KEY:
        print("[WARN] WB_INGEST_KEY 未设置，跳过写云表（仓库里的 data/daily.json 已生成）")
        return 0

    body = json.dumps({"d": latest, "kind": "daily", "k": INGEST_KEY,
                       "payload": payload}, ensure_ascii=False).encode("utf-8")
    # on_conflict=d,kind + merge-duplicates：同一交易日重复跑是覆盖，不再堆重复行。
    req = urllib.request.Request(
        CLOUD + "/wb_daily?on_conflict=d,kind", data=body, method="POST",
        headers={"x-wb-webapp-access-key": PUBKEY,
                 "Content-Type": "application/json",
                 "Prefer": "resolution=merge-duplicates,return=minimal"})
    try:
        r = urllib.request.urlopen(req, timeout=30)
        print("[OK] 云表写入", r.status)
    except Exception as e:
        msg = ""
        try:
            msg = e.read().decode("utf-8", "ignore")[:160]
        except Exception:
            pass
        print("[ERR] 云表写入失败:", type(e).__name__, msg or str(e)[:200])
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
