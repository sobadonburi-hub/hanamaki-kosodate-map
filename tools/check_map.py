#!/usr/bin/env python3
"""はなまき子育てマップ 自動点検ロボット（AI・トークン不使用）

index.html の DATA を読み、次を点検して report.md を作る。
  1. 構造チェック: 掲載件数バッジとDATA件数の一致、座標の範囲、必須項目、重複名
  2. リンク点検: url の生存確認（2回連続で失敗した場合のみ「リンク切れ」）
  3. 内容の変化: ページ本文のハッシュ、休止・閉鎖などのキーワードの新規出現
結果は monitor/link_snapshot.json に保存し、前回との差分だけを報告する。
"""
import hashlib, json, re, sys, time, datetime, concurrent.futures as cf
from pathlib import Path
import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).resolve().parent.parent
HTML = ROOT / "index.html"
SNAP = ROOT / "monitor" / "link_snapshot.json"
REPORT = ROOT / "monitor" / "report.md"
UA = "Mozilla/5.0 (compatible; HanamakiMapChecker/1.0; +https://sobadonburi-hub.github.io/hanamaki-kosodate-map/)"
KEYWORDS = ["休止", "休園", "閉園", "閉校", "閉所", "閉館", "休校", "終了しました", "廃止", "移転", "募集停止", "受付終了", "営業終了", "閉店", "解散"]
# 花巻市・北上市周辺の座標範囲（外れていたら位置ミスの疑い）
LAT = (39.15, 39.55)
LON = (140.85, 141.40)
JST = datetime.timezone(datetime.timedelta(hours=9))


def load_data():
    s = HTML.read_text(encoding="utf-8")
    i = s.index("const DATA = [") + len("const DATA = ")
    j = s.index("\n];", i) + 2
    data = json.loads(s[i:j])
    m = re.search(r'<span class="badge">(\d+)件掲載</span>', s)
    badge = int(m.group(1)) if m else None
    return data, badge


def structure_check(data, badge):
    out = []
    if badge != len(data):
        out.append(f"掲載件数バッジ（{badge}件）とDATAの実数（{len(data)}件）が一致しません")
    seen = {}
    for d in data:
        key = (d["category"], d["name"])
        seen[key] = seen.get(key, 0) + 1
        for f in ("category", "name", "address"):
            if not d.get(f):
                out.append(f"必須項目 {f} が空: {d.get('name')}")
        if d.get("hasLocation"):
            lat, lon = d.get("lat"), d.get("lon")
            if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)) or not (LAT[0] <= lat <= LAT[1] and LON[0] <= lon <= LON[1]):
                out.append(f"座標が範囲外・不正: {d['name']}（{lat}, {lon}）")
    for (cat, name), n in seen.items():
        if n > 1:
            out.append(f"同名の重複登録: {name}（{cat}）{n}件")
    return out


def fetch(url):
    last = None
    for attempt in range(2):
        try:
            r = requests.get(url, headers={"User-Agent": UA, "Accept-Language": "ja"}, timeout=25, allow_redirects=True)
            return r, None
        except Exception as e:  # noqa
            last = f"{type(e).__name__}"
            time.sleep(2)
    return None, last


def inspect(url):
    r, err = fetch(url)
    if r is None:
        return {"status": 0, "error": err}
    res = {"status": r.status_code, "final": r.url}
    ctype = r.headers.get("content-type", "")
    if r.status_code < 400 and "html" in ctype.lower():
        try:
            soup = BeautifulSoup(r.content, "html.parser")
            for t in soup(["script", "style", "noscript"]):
                t.decompose()
            text = re.sub(r"\s+", " ", soup.get_text(" ", strip=True))
            text = re.sub(r"\d+", "0", text)  # 日付・カウンタの揺れを吸収
            res["hash"] = hashlib.sha256(text.encode()).hexdigest()[:16]
            res["kw"] = sorted(k for k in KEYWORDS if k in text)
        except Exception:
            pass
    return res


def main():
    data, badge = load_data()
    prev = json.loads(SNAP.read_text(encoding="utf-8")) if SNAP.exists() else {}
    baseline = not prev
    urls = {}
    for d in data:
        u = (d.get("url") or "").strip()
        if u.startswith("http"):
            urls.setdefault(u, []).append(d)

    results = {}
    with cf.ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(inspect, u): u for u in urls}
        for f in cf.as_completed(futs):
            results[futs[f]] = f.result()

    snap = {}
    dead, blocked, changed, newkw, moved = [], [], [], [], []
    for u, r in results.items():
        p = prev.get(u, {})
        entry = {"status": r.get("status", 0), "hash": r.get("hash", p.get("hash")), "kw": r.get("kw", p.get("kw", [])), "fails": 0}
        ok = 0 < r["status"] < 400
        if ok:
            entry["fails"] = 0
        elif r["status"] in (401, 403, 429, 999):
            entry["fails"] = p.get("fails", 0)  # ボット対策による拒否は「確認不可」
            blocked.append(u)
        else:
            entry["fails"] = p.get("fails", 0) + 1
            if entry["fails"] >= 2:
                dead.append((u, r.get("status") or r.get("error")))
        if ok and p:
            if p.get("hash") and r.get("hash") and p["hash"] != r["hash"]:
                changed.append(u)
            add = sorted(set(r.get("kw", [])) - set(p.get("kw", [])))
            if add:
                newkw.append((u, add))
            fin = r.get("final", "")
            if fin and re.sub(r"^https?://(www\.)?", "", fin).split("/")[0] != re.sub(r"^https?://(www\.)?", "", u).split("/")[0]:
                moved.append((u, fin))
        snap[u] = entry

    autofix = []
    if badge is not None and badge != len(data):
        h = HTML.read_text(encoding="utf-8")
        h = h.replace(f'<span class="badge">{badge}件掲載</span>', f'<span class="badge">{len(data)}件掲載</span>')
        HTML.write_text(h, encoding="utf-8")
        autofix.append(f"掲載件数バッジを{badge}件→{len(data)}件に自動修正しました")
        badge = len(data)
    struct = structure_check(data, badge)
    now = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")

    def names(u):
        return "、".join(f"{d['name']}" for d in urls[u][:3]) + ("ほか" if len(urls[u]) > 3 else "")

    lines = [f"# 自動点検レポート（{now} JST）", "", f"点検対象: 掲載{len(data)}件／リンク{len(urls)}件", ""]
    n_find = 0
    if autofix:
        lines += ["## 自動修正（ロボットが直しました）", *[f"- {x}" for x in autofix], ""]
    if struct:
        n_find += len(struct)
        lines += ["## 構造チェック", *[f"- {x}" for x in struct], ""]
    if dead:
        n_find += len(dead)
        lines += ["## リンク切れの疑い（2回連続で応答なし／エラー）", *[f"- {names(u)}：{u}（{st}）" for u, st in dead], ""]
    if newkw:
        n_find += len(newkw)
        lines += ["## 休止・閉鎖などの語が新しく現れたページ（要確認）", *[f"- {names(u)}：{u}（{'・'.join(k)}）" for u, k in newkw], ""]
    if moved:
        n_find += len(moved)
        lines += ["## 別のドメインへ転送されるようになったリンク", *[f"- {names(u)}：{u} → {f}" for u, f in moved], ""]
    if changed:
        lines += ["## ページ内容が変わった（参考。更新の可能性）", *[f"- {names(u)}：{u}" for u in changed], ""]
    if blocked:
        lines += [f"（参考）自動アクセスを拒否されて確認できなかったページ: {len(blocked)}件", ""]
    if baseline:
        lines += ["初回の点検です。今回の結果を基準として保存しました。次回から差分を報告します。", ""]
    if n_find == 0 and not changed:
        lines += ["問題は見つかりませんでした。", ""]

    SNAP.parent.mkdir(exist_ok=True)
    SNAP.write_text(json.dumps(snap, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8")
    REPORT.write_text("\n".join(lines), encoding="utf-8")
    # 要対応があるときだけ Issue を作る（GitHub Actions 側が使う）
    Path(ROOT / "monitor" / "has_findings").write_text("1" if (n_find > 0 and not baseline) else "0")
    print("\n".join(lines))


if __name__ == "__main__":
    sys.exit(main())
